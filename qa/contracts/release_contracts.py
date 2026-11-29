"""Acceptance assertions for an integrated, synthetic release-observation fixture.

The owning backend supplies release_observations from its in-process harness.
Each observation records HTTP/cXML behavior and committed side effects.
"""

import pytest


@pytest.mark.parametrize("scenario", [
    "expired_callback", "future_callback", "concurrent_terminal_retry",
    "sequential_gather_retry", "concurrent_gather_retry", "distinct_gather_turns",
])
def test_callback_effects_match_contract(release_observations, scenario):
    observation = release_observations[scenario]
    rejected = scenario in {"expired_callback", "future_callback"}
    assert observation["accepted"] is (not rejected)
    expected = 0 if rejected else 2 if scenario == "distinct_gather_turns" else 1
    assert observation["committed_effects"] == expected
    assert observation["upstream_operations"] <= expected
    assert observation["unexpected_egress"] == 0


@pytest.mark.parametrize("action", ["booking", "sms", "delivery"])
@pytest.mark.parametrize("has_receipt", [False, True])
def test_confirmation_matches_backend_receipt(release_observations, action, has_receipt):
    observation = release_observations[f"{action}:{'receipt' if has_receipt else 'no_receipt'}"]
    assert observation["confirmed"] is has_receipt
    assert bool(observation["committed_receipt_id"]) is has_receipt
    assert observation["duplicate_effects"] == 0


@pytest.mark.parametrize("failure", ["no_staff", "timeout", "provider_error"])
def test_emergency_fallback_is_explicit(release_observations, failure):
    observation = release_observations[f"handoff:{failure}"]
    assert observation["emergency_guidance_delivered"] is True
    assert observation["claimed_transfer"] is False
    assert observation["claimed_notification"] is False
    assert observation["unexpected_egress"] == 0
