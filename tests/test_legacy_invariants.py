"""Legacy invariants, recalculated independently of the implementation.

The acceptance finding was that some expectations had been made to follow the
implementation, so a change in behaviour silently carried its test along with it. Every
number here is computed from first principles in this file, with the arithmetic written
out, and compared against the application. If the implementation changes, these fail --
which is the point.

Deliberately hardcoded rather than imported:
  - the FX rate and the provider per-unit prices
  - the characters-per-minute assumptions
  - the CAD ceiling and its USD conversion
  - the maximum duration arithmetic

If one of these needs to change, that is a decision, not a refactor.
"""
from __future__ import annotations

import os

import pytest

# --- Independently stated facts, not read from the app ---------------------

AUDITED_FX = 1.36            # CAD per USD, from the Phase 2 audit
WORST_CASE_FX = 1.40         # planning assumption, not a guarantee
CAD_CEILING = 5.00           # approved pilot ceiling
EL_USD_PER_1K_CHARS = 0.18   # ElevenLabs subscription-credit effective rate
SIGNALWIRE_USD_PER_MIN = 0.0066
STT_USD_PER_MIN = 0.01118
LLM_USD_PER_MIN = 0.005
AVG_CHARS_PER_MIN = 425
MAX_CHARS_PER_MIN = 900
MAX_CHARS_PER_CALL = 30000
FX_BUFFER = 1.08


def _all_in_usd_per_min():
    """All-in audited rate: 0.135 CAD/min converted at 1.36."""
    cad_per_min = (SIGNALWIRE_USD_PER_MIN * AUDITED_FX
                   + STT_USD_PER_MIN * AUDITED_FX
                   + LLM_USD_PER_MIN * AUDITED_FX
                   + EL_USD_PER_1K_CHARS / 1000.0 * AVG_CHARS_PER_MIN * AUDITED_FX)
    return cad_per_min / AUDITED_FX


def _ceiling_usd(duration_seconds, provider="signalwire"):
    """Worst-case cost, computed here from stated constants."""
    minutes = max(duration_seconds / 60.0, 0.1)
    chars = min(minutes * MAX_CHARS_PER_MIN, MAX_CHARS_PER_CALL)
    tts = EL_USD_PER_1K_CHARS / 1000.0 * chars
    other = SIGNALWIRE_USD_PER_MIN + STT_USD_PER_MIN + LLM_USD_PER_MIN
    return round((minutes * other + tts) * FX_BUFFER, 4)


def _max_duration(budget_usd):
    lo, hi = 0, 3600
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if _ceiling_usd(mid) <= budget_usd:
            lo = mid
        else:
            hi = mid - 1
    return lo


# ---------------------------------------------------------------------------
# Budget: one authoritative figure, reconciled
# ---------------------------------------------------------------------------

def test_audited_all_in_rate_is_about_0_135_cad_per_minute():
    cad = _all_in_usd_per_min() * AUDITED_FX
    assert abs(cad - 0.135) < 0.005, f"independent all-in {cad:.4f} CAD/min"


@pytest.fixture(autouse=True)
def _clean_budget_env():
    """Scrub budget env left by sibling fixtures.

    test_tenant_handoff sets MONTHLY_BUDGET_LIMIT_CAD=20.00 for multi-call suites and does
    not restore it, so a later test that reads the environment would assert against
    someone else's fixture rather than the shipped default.
    """
    keys = ("MONTHLY_BUDGET_LIMIT_CAD", "MONTHLY_BUDGET_LIMIT_USD",
            "BUDGET_FX_USD_CAD", "BUDGET_FX_WORST_CASE_USD_CAD",
            "MAX_CALL_DURATION_SECONDS", "REQUESTED_MAX_CALL_DURATION_SECONDS")
    saved = {k: os.environ.pop(k) for k in keys if k in os.environ}
    yield
    for k in keys:
        os.environ.pop(k, None)
    os.environ.update(saved)


def _fresh():
    """A settings instance built now, from a clean budget environment."""
    from config import AppSettings
    return AppSettings()


def test_usd_cap_is_the_cad_ceiling_at_worst_case_fx():
    settings = _fresh()
    assert abs(settings.MONTHLY_BUDGET_LIMIT_CAD - CAD_CEILING) < 1e-9
    expected = round(CAD_CEILING / WORST_CASE_FX, 2)
    assert abs(settings.MONTHLY_BUDGET_LIMIT_USD - expected) < 0.02, (
        f"USD cap {settings.MONTHLY_BUDGET_LIMIT_USD} != {expected} "
        f"(= {CAD_CEILING} CAD / {WORST_CASE_FX})"
    )


def test_usd_cap_never_exceeds_the_cad_ceiling_at_worst_case_fx():
    settings = _fresh()
    assert settings.MONTHLY_BUDGET_LIMIT_USD * WORST_CASE_FX <= CAD_CEILING + 0.02


# ---------------------------------------------------------------------------
# Ceiling: independently reproduced
# ---------------------------------------------------------------------------

def test_ceiling_matches_independent_arithmetic():
    from voice_engine import VoiceEngine as V
    for duration in (60, 180, 300, 600, 1073, 1140):
        got = V.calculate_call_cost_ceiling(duration)["cost_total_max"]
        want = _ceiling_usd(duration)
        assert abs(got - want) < 0.01, f"{duration}s: app {got} vs independent {want}"


def test_ceiling_bounds_the_maximum_character_case():
    """At max chars/min the independent ceiling must still cover the bill."""
    minutes = 10
    worst = (EL_USD_PER_1K_CHARS / 1000.0 * min(minutes * MAX_CHARS_PER_MIN, MAX_CHARS_PER_CALL)
             + minutes * (SIGNALWIRE_USD_PER_MIN + STT_USD_PER_MIN + LLM_USD_PER_MIN))
    assert worst <= _ceiling_usd(minutes * 60) + 1e-6


# ---------------------------------------------------------------------------
# Duration: derived, and matches the independent calculation
# ---------------------------------------------------------------------------

def test_effective_duration_matches_independent_max_duration():
    settings = _fresh()
    expected = min(settings.REQUESTED_MAX_CALL_DURATION_SECONDS,
                   _max_duration(settings.MONTHLY_BUDGET_LIMIT_USD))
    assert settings.MAX_CALL_DURATION_SECONDS == expected, (
        f"app {settings.MAX_CALL_DURATION_SECONDS} vs independent {expected}"
    )


def test_1140_seconds_does_not_fit_the_approved_ceiling():
    """The operator's chosen starting value exceeds what the budget can reserve."""
    assert _ceiling_usd(1140) > CAD_CEILING / WORST_CASE_FX


def test_pilot_durations_fit():
    for duration, label in ((180, "proposal"), (300, "config")):
        assert _ceiling_usd(duration) <= CAD_CEILING / WORST_CASE_FX, label


# ---------------------------------------------------------------------------
# The ceiling must bound every billable operation, not just TTS
# ---------------------------------------------------------------------------

def test_ceiling_includes_every_billable_operation():
    """Telephony, STT, LLM and TTS must all appear in the ceiling."""
    from voice_engine import VoiceEngine as V
    total = V.calculate_call_cost_ceiling(600)["cost_total_max"]
    tts_only = _ceiling_usd(600) - round((600 / 60.0) * (
        SIGNALWIRE_USD_PER_MIN + STT_USD_PER_MIN + LLM_USD_PER_MIN) * FX_BUFFER, 4)
    assert total > tts_only, "ceiling equals TTS alone: other operations are unaccounted"


def test_no_billable_kind_is_missing_from_the_ledger():
    """The ledger must have a field for every kind the ceiling prices."""
    from usage_ledger import KNOWN_KINDS
    for kind in ("tts_chars", "llm_tokens", "stt_seconds", "ops"):
        assert kind in KNOWN_KINDS, f"{kind} is billable but untracked"
