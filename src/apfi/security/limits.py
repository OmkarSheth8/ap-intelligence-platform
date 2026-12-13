"""Usage limits for the public application: per-session request caps, a minimum interval between a session's AI
requests, and a process-wide requests-per-minute limit across every visitor.

These limit how often paid AI is *asked for*; the spending guards (``apfi.security.spend``) limit what it may
*cost*. Both must allow a request. Nothing here raises on a bad configuration: a zero cap allows nothing.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field

KINDS = ("live_extractions", "assistant_questions", "ai_explanations", "uploads")


@dataclass
class SessionUsage:
    """One visitor's counters, kept in that visitor's session state only."""

    limits: dict[str, int]
    min_interval_s: float
    used: dict[str, int] = field(default_factory=lambda: {k: 0 for k in KINDS})
    last_ai_at: float | None = None
    clock: Callable[[], float] = time.monotonic

    def remaining(self, kind: str) -> int:
        return max(int(self.limits.get(kind, 0)) - self.used.get(kind, 0), 0)

    def check(self, kind: str, n: int = 1, *, ai: bool = True) -> str | None:
        """Why ``n`` more requests of this kind are refused now, or None."""
        if kind not in KINDS:
            return f"unknown request kind {kind!r}"
        if self.remaining(kind) < n:
            return (f"this session's limit for {kind.replace('_', ' ')} is reached "
                    f"({self.limits.get(kind, 0)}); open the application in a new tab to start a new session")
        if ai and self.last_ai_at is not None:
            wait = self.min_interval_s - (self.clock() - self.last_ai_at)
            if wait > 0:
                return f"please wait {wait:.0f} s between AI requests"
        return None

    def record(self, kind: str, n: int = 1, *, ai: bool = True) -> None:
        self.used[kind] = self.used.get(kind, 0) + n
        if ai:
            self.last_ai_at = self.clock()


class RateLimiter:
    """At most ``per_minute`` AI requests per rolling minute in this server process (all visitors)."""

    def __init__(self, per_minute: int, clock: Callable[[], float] = time.monotonic) -> None:
        self.per_minute = int(per_minute)
        self.clock = clock
        self._times: deque[float] = deque()
        self._lock = threading.Lock()

    def acquire(self) -> bool:
        with self._lock:
            now = self.clock()
            while self._times and now - self._times[0] >= 60:
                self._times.popleft()
            if self.per_minute <= 0 or len(self._times) >= self.per_minute:
                return False
            self._times.append(now)
            return True
