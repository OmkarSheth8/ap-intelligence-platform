"""Public live AI needs the operator's opt-in and a stated provider-side hard limit; a key alone never suffices."""

from __future__ import annotations

import pytest

from apfi.services import operator_opt_in


@pytest.fixture
def public(settings):
    return settings.settings.public


def test_without_the_opt_in_live_ai_stays_off(public):
    ok, why = operator_opt_in(public, {"APFI_PROVIDER_HARD_LIMIT_USD": "10"})
    assert not ok and "APFI_LIVE_AI" in why


@pytest.mark.parametrize("limit", [None, "", "0", "-5", "abc", "NaN", "Infinity", "100.01", "1e9"])
def test_without_a_valid_stated_limit_live_ai_stays_off(public, limit):
    env = {"APFI_LIVE_AI": "on"}
    if limit is not None:
        env["APFI_PROVIDER_HARD_LIMIT_USD"] = limit
    ok, why = operator_opt_in(public, env)
    assert not ok and "APFI_PROVIDER_HARD_LIMIT_USD" in why


def test_opt_in_with_a_stated_limit_switches_live_ai_on(public):
    ok, why = operator_opt_in(public, {"APFI_LIVE_AI": " ON ", "APFI_PROVIDER_HARD_LIMIT_USD": "10.00"})
    assert ok and "10.00" in why


def test_the_recommended_public_limits_are_configured(settings):
    p = settings.settings.public
    assert p.daily_budget_usd == p.daily_budget_usd.__class__("1.00")
    assert p.session_limits.live_extractions == 5 and p.session_limits.assistant_questions == 10
