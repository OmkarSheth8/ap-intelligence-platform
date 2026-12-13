"""Why live AI is unavailable is told by cause, in plain words, and never as a problem with the document."""

from __future__ import annotations

import pytest

from app.state import plain_reason


@pytest.mark.parametrize("why, expected", [
    ("no API key is configured", "missing credentials"),
    ("live AI is switched off in the configuration", "switched off in this server's configuration"),
    ("public live AI is not switched on (APFI_LIVE_AI is not 'on')", "not been enabled by this server's operator"),
    ("no provider-side hard limit is stated (APFI_PROVIDER_HARD_LIMIT_USD must be an amount above 0 and at most "
     "100)", "not been enabled"),
    ("the spending guard is not available (no spending ledger is configured)", "safeguard is not available"),
    ("the AI spending limit has been reached", "spending limit has been reached"),
    ("this session's limit for live extractions is reached (5); open the application in a new tab to start a new "
     "session", "session's limit"),
    ("please wait 3 s between AI requests", "wait"),
    ("the demo is busy; try again in a minute", "busy"),
    ("something unexpected", "not available right now"),
])
def test_each_cause_has_its_own_plain_message(why, expected):
    message = plain_reason(why)
    assert expected in message
    assert "APFI_" not in message and "not readable" not in message.lower()
