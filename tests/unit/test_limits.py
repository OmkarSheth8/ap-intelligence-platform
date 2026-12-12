"""Per-session caps, the minimum interval and the process-wide rate limit."""

from __future__ import annotations

import threading

from apfi.security.limits import RateLimiter, SessionUsage


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def test_a_session_cap_refuses_once_reached():
    usage = SessionUsage({"assistant_questions": 2}, 0)
    for _ in range(2):
        assert usage.check("assistant_questions") is None
        usage.record("assistant_questions")
    assert "limit" in usage.check("assistant_questions") and usage.remaining("assistant_questions") == 0


def test_a_batch_larger_than_the_remaining_cap_is_refused_whole():
    usage = SessionUsage({"live_extractions": 5}, 0)
    usage.record("live_extractions", 4)
    assert usage.check("live_extractions", 2) is not None and usage.check("live_extractions", 1) is None


def test_the_minimum_interval_between_ai_requests():
    clock = Clock()
    usage = SessionUsage({"assistant_questions": 10}, 3, clock=clock)
    usage.record("assistant_questions")
    assert "wait" in usage.check("assistant_questions")
    clock.t += 3
    assert usage.check("assistant_questions") is None


def test_zero_and_unknown_caps_allow_nothing():
    assert SessionUsage({}, 0).check("uploads") is not None
    assert SessionUsage({"uploads": 1}, 0).check("transfers") is not None


def test_the_rate_limiter_holds_across_threads_and_recovers_after_a_minute():
    clock = Clock()
    limiter = RateLimiter(5, clock=clock)
    results = []
    threads = [threading.Thread(target=lambda: results.append(limiter.acquire())) for _ in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results.count(True) == 5
    clock.t += 60
    assert limiter.acquire() is True
    assert RateLimiter(0).acquire() is False
