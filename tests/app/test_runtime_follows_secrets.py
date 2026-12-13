"""Live AI follows the operator's secrets without a reboot.

Streamlit updates the environment when an app's secrets change, but keeps the process (and its cached resources).
The AI runtime is cached per fingerprint of the inputs that decide it, so a key added after start-up is used, and
switching live AI off or removing the key takes effect at once. No client is ever built against the network."""

from __future__ import annotations

import pytest

from app import state
from apfi import services

NAMES = ("OPENAI_API_KEY", "APFI_LIVE_AI", "APFI_PROVIDER_HARD_LIMIT_USD", "APFI_DEV_SPEND_LEDGER")


@pytest.fixture
def secrets(monkeypatch, reference_environment, tmp_path):
    monkeypatch.setattr(state, "environment", lambda: reference_environment)
    monkeypatch.setattr(state, "make_client", lambda ai, dotenv: object())        # a stand-in, never a real client
    monkeypatch.setattr(state, "app_guard", lambda loaded, environ: services.app_guard(loaded, environ, base=tmp_path))
    for name in NAMES:
        monkeypatch.delenv(name, raising=False)
    state._ai_runtime.clear()
    state._assistant.clear()
    yield monkeypatch
    state._ai_runtime.clear()
    state._assistant.clear()


def _turn_on(monkeypatch, key="sk-test-not-a-real-key"):
    monkeypatch.setenv("OPENAI_API_KEY", key)
    monkeypatch.setenv("APFI_LIVE_AI", "on")
    monkeypatch.setenv("APFI_PROVIDER_HARD_LIMIT_USD", "10")


def test_a_key_added_after_start_up_is_used(secrets):
    assert not state.ai_runtime().live and "no API key" in state.ai_runtime().reason
    _turn_on(secrets)
    rt = state.ai_runtime()
    assert rt.live
    assert state.assistant().provider is rt.provider


def test_switching_live_ai_off_or_removing_the_key_takes_effect_at_once(secrets):
    _turn_on(secrets)
    assert state.ai_runtime().live
    secrets.setenv("APFI_LIVE_AI", "off")
    assert not state.ai_runtime().live and state.assistant().provider is None
    secrets.setenv("APFI_LIVE_AI", "on")
    assert state.ai_runtime().live
    secrets.delenv("OPENAI_API_KEY")
    assert not state.ai_runtime().live


def test_unchanged_secrets_keep_one_runtime_so_a_billing_block_holds(secrets):
    _turn_on(secrets)
    rt = state.ai_runtime()
    assert state.ai_runtime() is rt
    rt.extraction.blocked = "the provider reported its spending limit"
    assert not state.ai_runtime().live                     # the same runtime: nothing more is sent
    _turn_on(secrets, key="sk-test-another-key")           # the operator replaces the key
    assert state.ai_runtime().live


def test_the_fingerprint_never_contains_the_key(secrets):
    _turn_on(secrets)
    assert "sk-test" not in state.runtime_inputs()
