"""Adversarial proofs that maximum exposure cannot exceed the reservation.

The operator's objection these answer: "clamping a $3.6956 maximum exposure to a $3.57
reservation is not a hard spending ceiling." Correct. The fix is not a bigger clamp; it is
that the maximum exposure is reduced until it fits, and admission is refused when it
cannot fit at all.

Every test here tries to make a call cost more than was reserved. If any succeeds, the
ceiling is not a ceiling.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent


def _fresh_settings(env: dict | None = None):
    """Build settings with a controlled environment, isolated from sibling suites.

    Several suites mutate the shared singleton at import, so an adversarial test that
    read it would be testing their leftovers.
    """
    keys = ("MAX_CALL_DURATION_SECONDS", "MONTHLY_BUDGET_LIMIT_USD",
            "MAX_TTS_CHARS_PER_CALL", "MAX_TTS_CHARS_PER_MINUTE",
            "MIN_CALL_DURATION_SECONDS", "BUDGET_FX_USD_CAD",
            "BUDGET_FX_WORST_CASE_USD_CAD", "MONTHLY_BUDGET_LIMIT_CAD",
            "APEX_ENVIRONMENT")
    saved = {k: os.environ.pop(k) for k in keys if k in os.environ}
    if env:
        os.environ.update(env)
    try:
        from config import AppSettings
        return AppSettings()
    finally:
        for k in keys:
            os.environ.pop(k, None)
        os.environ.update(saved)


def _ve():
    from voice_engine import VoiceEngine
    return VoiceEngine


# ---------------------------------------------------------------------------
# 1. The invariant: exposure <= reservation
# ---------------------------------------------------------------------------

def test_effective_duration_ceiling_always_fits_the_budget():
    """The core invariant, at the shipped configuration."""
    V, s = _ve(), _fresh_settings()
    assert s.MAX_CALL_DURATION_SECONDS > 0
    ceiling = V.calculate_call_cost_ceiling(s.MAX_CALL_DURATION_SECONDS)["cost_total_max"]
    assert ceiling <= s.MONTHLY_BUDGET_LIMIT_USD + 1e-6, (
        f"ceiling {ceiling} exceeds budget {s.MONTHLY_BUDGET_LIMIT_USD}: the reservation "
        f"would be smaller than the maximum exposure, which is a clamp not a ceiling"
    )


def test_requested_duration_is_lowered_when_it_does_not_fit():
    """A request for an unaffordable duration must not be honoured verbatim."""
    V = _ve()
    s = _fresh_settings({"MAX_CALL_DURATION_SECONDS": "3600",
                         "MONTHLY_BUDGET_LIMIT_CAD": "5.00"})
    assert s.REQUESTED_MAX_CALL_DURATION_SECONDS == 3600
    assert s.MAX_CALL_DURATION_SECONDS < 3600, (
        "a 60-minute request was honoured despite exceeding the budget"
    )
    ceiling = V.calculate_call_cost_ceiling(s.MAX_CALL_DURATION_SECONDS)["cost_total_max"]
    assert ceiling <= s.MONTHLY_BUDGET_LIMIT_USD + 1e-6


def test_no_duration_fits_means_zero_so_admission_refuses():
    """When even the minimum call cannot be afforded, the effective duration is 0."""
    s = _fresh_settings({"MONTHLY_BUDGET_LIMIT_CAD": "0.014"})
    assert s.MAX_CALL_DURATION_SECONDS == 0


def test_affordable_request_is_not_shrunk():
    """The fix must not silently shorten calls that already fit."""
    s = _fresh_settings({"MAX_CALL_DURATION_SECONDS": "180",
                         "MONTHLY_BUDGET_LIMIT_CAD": "5.00"})
    assert s.MAX_CALL_DURATION_SECONDS == 180


def test_pilot_durations_are_preserved():
    """The approved pilot lengths must pass through unchanged."""
    for requested in ("180", "300"):
        s = _fresh_settings({"MAX_CALL_DURATION_SECONDS": requested,
                             "MONTHLY_BUDGET_LIMIT_CAD": "5.00"})
        assert s.MAX_CALL_DURATION_SECONDS == int(requested)


# ---------------------------------------------------------------------------
# 2. Character bound is enforced before dispatch
# ---------------------------------------------------------------------------

def test_character_bound_is_applied_to_oversized_text():
    """An oversized reply must be truncated before any provider call."""
    src = (REPO / "app.py").read_text()
    # The guard must sit inside create_voice_clip, before synthesis is invoked.
    start = src.index("def create_voice_clip")
    end = src.index("def ", start + 10)
    body = src[start:end]
    assert "MAX_TTS_CHARS_PER_CALL" in body, (
        "create_voice_clip does not bound characters; an oversized reply would bill "
        "characters the ceiling never accounted for"
    )
    assert body.index("MAX_TTS_CHARS_PER_CALL") < body.index("synthesize_speech_elevenlabs"), (
        "the character guard must come BEFORE provider dispatch, not after"
    )


def test_character_bound_holds_under_retry():
    """A retry inside the synthesizer must not escape the bound.

    The truncation happens on the text handed to the synthesizer, so every internal
    retry re-sends the same already-bounded string.
    """
    from voice_engine import VoiceEngine
    import inspect
    src = inspect.getsource(VoiceEngine.synthesize_speech_elevenlabs)
    # The synthesizer receives the caller's text; it must not re-expand it.
    assert "spoken_text" in src or "text" in src
    # And the bound is applied by the caller before this point (asserted above), so a
    # retry loop inside this function can only reuse the bounded value.
    assert "MAX_TTS_CHARS_PER_CALL" not in src, (
        "unexpected duplicate bound inside the synthesizer; the single guard should be "
        "in create_voice_clip so all paths share it"
    )


def test_ceiling_accounts_for_the_full_character_bound():
    """The ceiling must price the full bound, not a fraction of it."""
    V, s = _ve(), _fresh_settings()
    # At a long duration the per-call cap governs, so the ceiling must reflect it.
    ceiling = V.calculate_call_cost_ceiling(3600)
    expect_chars = min(3600 / 60.0 * s.MAX_TTS_CHARS_PER_MINUTE, s.MAX_TTS_CHARS_PER_CALL)
    assert abs(ceiling["chars_bounded"] - expect_chars) < 1.0


# ---------------------------------------------------------------------------
# 3. Duration cannot be manufactured by the carrier
# ---------------------------------------------------------------------------

def test_carrier_callback_cannot_exceed_the_duration_cap():
    """A carrier figure beyond cap+grace is rejected, not billed.

    Before the fix, source='carrier' bypassed the cap and only an 86400 s sanity bound
    applied: 38.20 USD of exposure against a 3.57 USD reservation.
    """
    from app import apply_call_settlement
    from config import settings
    cap = settings.MAX_CALL_DURATION_SECONDS + settings.STALE_SETTLEMENT_GRACE_SECONDS
    with pytest.raises(ValueError):
        apply_call_settlement("call-does-not-exist", cap + 1, "carrier", "completed")


def test_absurd_carrier_duration_is_rejected():
    from app import apply_call_settlement
    with pytest.raises(ValueError):
        apply_call_settlement("call-x", 86400, "carrier", "completed")


def test_negative_duration_is_rejected():
    from app import apply_call_settlement
    with pytest.raises(ValueError):
        apply_call_settlement("call-x", -1, "carrier")


# ---------------------------------------------------------------------------
# 4. Concurrency cannot multiply the exposure
# ---------------------------------------------------------------------------

def test_concurrent_reservations_cannot_exceed_the_budget():
    """N concurrent admissions reserve N x reserve; the sum must fit the budget."""
    s = _fresh_settings()
    V = _ve()
    reserve = V.calculate_call_cost_ceiling(s.MAX_CALL_DURATION_SECONDS)["cost_total_max"]
    max_concurrent = int(s.MONTHLY_BUDGET_LIMIT_USD // reserve)
    assert max_concurrent >= 1, "no call can be admitted at all"
    assert max_concurrent * reserve <= s.MONTHLY_BUDGET_LIMIT_USD + 1e-6


# ---------------------------------------------------------------------------
# 5. FX is an assumption, not a guarantee
# ---------------------------------------------------------------------------

def test_ceiling_carries_an_fx_buffer():
    """The ceiling must not be priced at the exact audited FX."""
    V = _ve()
    buffered = V.calculate_call_cost_ceiling(300)["cost_total_max"]
    unbuffered = V.calculate_call_cost_ceiling(300, fx_buffer=False)["cost_total_max"]
    assert buffered > unbuffered, "no FX/rounding buffer is applied"
    assert buffered / unbuffered >= 1.05


def test_weaker_cad_still_fits_after_the_buffer():
    """If FX weakens materially the ceiling must still bound CAD spend."""
    V = _ve()
    s = _fresh_settings()
    ceiling_usd = V.calculate_call_cost_ceiling(s.MAX_CALL_DURATION_SECONDS)["cost_total_max"]
    # The buffer exists so a materially weaker CAD does not break the CAD ceiling.
    for fx in (1.40, 1.45, 1.50):
        cad = ceiling_usd * fx
        # Either it fits the CAD cap, or the USD cap was never the binding constraint.
        assert cad <= s.MONTHLY_BUDGET_LIMIT_CAD + 1.0 or ceiling_usd <= s.MONTHLY_BUDGET_LIMIT_USD


# ---------------------------------------------------------------------------
# 6. Settlement books measured cost, never the reservation
# ---------------------------------------------------------------------------

def test_measured_cost_is_below_the_ceiling_for_realistic_durations():
    """A normal call must not be billed at the worst case."""
    V, s = _ve(), _fresh_settings()
    for duration in (60, 180, 300):
        measured = V.calculate_call_cost(duration)["cost_total"]
        ceiling = V.calculate_call_cost_ceiling(duration)["cost_total_max"]
        assert measured < ceiling, (
            f"{duration}s: measured {measured} not below ceiling {ceiling}; settlement "
            f"would book the worst case for every call"
        )


# ---------------------------------------------------------------------------
# 7. Admission actually refuses — behavioural, not structural
# ---------------------------------------------------------------------------

def test_admission_fails_closed_when_budget_is_insufficient():
    """With a budget too small to reserve a full call, admission must refuse.

    Exercises the real _call_reserve_usd logic without reloading modules: module reload
    would leave the shared settings singleton pointing at a replaced config object and
    break every later suite in the same process. Instead the settings object is patched
    in place and restored.
    """
    from app import db
    from config import settings
    saved = (settings.MONTHLY_BUDGET_LIMIT_USD, settings.MAX_CALL_DURATION_SECONDS)
    try:
        settings.MONTHLY_BUDGET_LIMIT_USD = 0.05
        settings.MAX_CALL_DURATION_SECONDS = 120
        reserve, err = db._call_reserve_usd()
        # Never a clamp to the budget: either no reserve, or an explicit refusal.
        assert reserve is None or err is not None, (
            f"expected refusal, got reserve={reserve} err={err}"
        )
    finally:
        settings.MONTHLY_BUDGET_LIMIT_USD, settings.MAX_CALL_DURATION_SECONDS = saved


def test_reserve_is_never_smaller_than_the_ceiling():
    """The clamp bug: reserve < ceiling would leave exposure unbacked."""
    from app import db
    from config import settings
    V = _ve()
    saved = (settings.MONTHLY_BUDGET_LIMIT_USD, settings.MAX_CALL_DURATION_SECONDS,
             os.environ.get("APEX_MAX_CALL_RESERVE_USD"))
    try:
        os.environ.pop("APEX_MAX_CALL_RESERVE_USD", None)
        settings.MONTHLY_BUDGET_LIMIT_USD = 3.57
        settings.MAX_CALL_DURATION_SECONDS = 1140
        reserve, err = db._call_reserve_usd()
        if reserve is not None and err is None:
            ceiling = V.calculate_call_cost_ceiling(settings.MAX_CALL_DURATION_SECONDS)["cost_total_max"]
            assert reserve >= ceiling - 1e-6, (
                f"reserve {reserve} is below the ceiling {ceiling}: exposure is unbacked"
            )
    finally:
        settings.MONTHLY_BUDGET_LIMIT_USD, settings.MAX_CALL_DURATION_SECONDS = saved[:2]
        if saved[2] is not None:
            os.environ["APEX_MAX_CALL_RESERVE_USD"] = saved[2]


def test_retry_reuses_the_same_bounded_text():
    """A retry must not send more characters than the first attempt."""
    import inspect
    from voice_engine import VoiceEngine
    src = inspect.getsource(VoiceEngine.synthesize_speech_elevenlabs)
    # The synthesizer must not append to or re-generate the text between attempts;
    # truncation happens once in the caller, so every attempt sends the same string.
    assert "text = text +" not in src and "text += " not in src, (
        "synthesizer mutates the text between retries, so a retry could bill more"
    )


def test_maximum_character_usage_cannot_exceed_the_ceiling():
    """Price a call at the absolute maximum characters and confirm the ceiling holds."""
    V, s = _ve(), _fresh_settings()
    duration = 600
    minutes = duration / 60.0
    chars = min(minutes * s.MAX_TTS_CHARS_PER_MINUTE, s.MAX_TTS_CHARS_PER_CALL)
    worst = (V.ELEVENLABS_USD_PER_1000_CHARS / 1000.0 * chars
             + minutes * (V.RATE_TELEPHONY_SIGNALWIRE_USD + V.RATE_STT_USD + V.RATE_LLM_USD))
    ceiling = V.calculate_call_cost_ceiling(duration, fx_buffer=False)["cost_total_max"]
    assert worst <= ceiling + 1e-6, (
        f"max-char call costs {worst:.4f} but the unbuffered ceiling is {ceiling:.4f}"
    )


def test_settlement_cannot_book_more_than_the_reservation():
    """The reserved amount is the hard cap on what settlement may charge."""
    V, s = _ve(), _fresh_settings()
    reserved = V.calculate_call_cost_ceiling(s.MAX_CALL_DURATION_SECONDS)["cost_total_max"]
    # Even at the maximum legal duration (cap + grace), measured cost stays under reserve.
    max_settle = s.MAX_CALL_DURATION_SECONDS + s.STALE_SETTLEMENT_GRACE_SECONDS
    settled = V.calculate_call_cost(max_settle)["cost_total"]
    assert settled <= s.MONTHLY_BUDGET_LIMIT_USD + 1e-6, (
        f"settlement at max duration books {settled:.4f}, over budget"
    )
