"""Fail-closed spending guard for paid AI calls: reserve the worst case first, settle with the actual cost.

Every paid request, in development tools and in the public application, goes through a ``SpendGuard``:

1. ``reserve(worst_case)`` opens ``BEGIN IMMEDIATE`` on the ledger file, so concurrent requests (threads,
   sessions or processes) serialize. It refuses unless *settled spend + open reservations + this reservation*
   stays within the cap for the period.
2. The request is made only with a granted reservation.
3. ``settle(reservation, actual)`` records the actual cost. An unknown cost (a timeout or connection error
   after the request may have been processed) settles at the reserved worst case.

An open reservation that is never settled (a crash) keeps counting against the cap: the guard fails closed.
A ledger that cannot be opened, a missing or invalid cap, or a zero cap refuses every reservation.

Amounts are integer micro-dollars in the ledger (1 USD = 1,000,000), Decimal in Python. This is an
application-level limit computed from reported token counts and configured prices; it is not a limit the
provider enforces, so a provider-side hard budget remains a recommended second layer.
"""

from __future__ import annotations

import sqlite3
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from pathlib import Path

from apfi.money import MoneyError, spending_limit

MICRO = Decimal("1000000")
_LOCK = threading.Lock()

_SCHEMA = """
CREATE TABLE IF NOT EXISTS spend (
    id TEXT PRIMARY KEY,
    period TEXT NOT NULL,
    purpose TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('reserved', 'settled')),
    reserved_micro INTEGER NOT NULL CHECK (reserved_micro >= 0),
    actual_micro INTEGER CHECK (actual_micro IS NULL OR actual_micro >= 0),
    created_at TEXT NOT NULL,
    settled_at TEXT
);
CREATE INDEX IF NOT EXISTS spend_period ON spend(period);
"""


def to_micro(amount: Decimal) -> int:
    """Round a cost UP to the next micro-dollar: rounding never lets spend slip under the cap."""
    return int((amount * MICRO).to_integral_value(rounding=ROUND_CEILING))


def cap_to_micro(cap: Decimal) -> int:
    """Round a cap DOWN to a whole micro-dollar: rounding never raises what may be spent."""
    return int((cap * MICRO).to_integral_value(rounding=ROUND_FLOOR))


def from_micro(micro: int) -> Decimal:
    return (Decimal(micro) / MICRO).quantize(Decimal("0.000001"))


@dataclass(frozen=True)
class Reservation:
    id: str
    amount: Decimal
    period: str


@dataclass(frozen=True)
class SpendStatus:
    cap: Decimal | None
    settled: Decimal
    reserved: Decimal
    period: str
    problem: str | None

    @property
    def remaining(self) -> Decimal:
        if self.cap is None or self.problem:
            return Decimal("0")
        return max(self.cap - self.settled - self.reserved, Decimal("0"))


class SpendGuard:
    """A cap on estimated paid-API spend. ``period`` is ``lifetime`` (development) or ``daily`` (public, UTC)."""

    def __init__(self, ledger: Path | None, cap_usd: object, *, period: str = "lifetime",
                 label: str = "spend") -> None:
        if period not in ("lifetime", "daily"):
            raise ValueError("period must be 'lifetime' or 'daily'")
        self.ledger = Path(ledger) if ledger else None
        self.period_kind = period
        self.label = label
        self.problem: str | None = None
        self.cap: Decimal | None = None
        try:
            self.cap = spending_limit(cap_usd, allow_zero=True)
        except MoneyError as exc:
            self.problem = f"the spending cap is not valid ({exc})"
        else:
            if self.cap == 0:
                self.problem = "the spending cap is USD 0, which allows no paid call"
        if self.ledger is None:
            self.problem = self.problem or "no spending ledger is configured"

    # ----------------------------------------------------------------- internals

    def _period(self) -> str:
        if self.period_kind == "lifetime":
            return "lifetime"
        return datetime.now(timezone.utc).strftime("%Y-%m-%d")

    def _connect(self) -> sqlite3.Connection:
        assert self.ledger is not None
        self.ledger.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.ledger, timeout=15, isolation_level=None)
        conn.executescript(_SCHEMA)
        return conn

    @staticmethod
    def _totals(conn: sqlite3.Connection, period: str) -> tuple[int, int]:
        settled, reserved = conn.execute(
            "SELECT COALESCE(SUM(CASE WHEN state='settled' THEN actual_micro END), 0), "
            "COALESCE(SUM(CASE WHEN state='reserved' THEN reserved_micro END), 0) FROM spend WHERE period=?",
            (period,)).fetchone()
        return int(settled), int(reserved)

    # -------------------------------------------------------------------- public

    def status(self) -> SpendStatus:
        period = self._period()
        if self.problem:
            return SpendStatus(self.cap, Decimal("0"), Decimal("0"), period, self.problem)
        try:
            with _LOCK:
                conn = self._connect()
                try:
                    settled, reserved = self._totals(conn, period)
                finally:
                    conn.close()
        except sqlite3.Error as exc:
            return SpendStatus(self.cap, Decimal("0"), Decimal("0"), period,
                               f"the spending ledger cannot be read ({type(exc).__name__})")
        return SpendStatus(self.cap, from_micro(settled), from_micro(reserved), period, None)

    def reserve(self, amount: Decimal, purpose: str) -> Reservation | None:
        """Reserve ``amount`` (the worst case of the call, every retry included). None means: do not call."""
        if self.problem or self.cap is None:
            return None
        if not isinstance(amount, Decimal) or not amount.is_finite() or amount < 0:
            return None
        period = self._period()
        micro = to_micro(amount)
        try:
            with _LOCK:
                conn = self._connect()
                try:
                    conn.execute("BEGIN IMMEDIATE")
                    settled, reserved = self._totals(conn, period)
                    if settled + reserved + micro > cap_to_micro(self.cap):
                        conn.execute("ROLLBACK")
                        return None
                    rid = uuid.uuid4().hex
                    conn.execute("INSERT INTO spend (id, period, purpose, state, reserved_micro, created_at) "
                                 "VALUES (?, ?, ?, 'reserved', ?, ?)",
                                 (rid, period, purpose[:120], micro, _now()))
                    conn.execute("COMMIT")
                finally:
                    conn.close()
        except sqlite3.Error:
            return None
        return Reservation(rid, from_micro(micro), period)

    def settle(self, reservation: Reservation, actual: Decimal | None) -> Decimal:
        """Record the actual cost; an unknown cost settles at the reserved worst case. Returns what was booked:
        zero when the reservation was already settled, since nothing is booked twice."""
        booked = reservation.amount if actual is None else actual
        micro = to_micro(booked)
        with _LOCK:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                updated = conn.execute("UPDATE spend SET state='settled', actual_micro=?, settled_at=? "
                                       "WHERE id=? AND state='reserved'", (micro, _now(), reservation.id)).rowcount
                conn.execute("COMMIT")
            finally:
                conn.close()
        return from_micro(micro) if updated == 1 else Decimal("0")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


@dataclass(frozen=True)
class ChainReservation:
    parts: tuple[Reservation, ...]

    @property
    def amount(self) -> Decimal:
        return max(p.amount for p in self.parts)


class GuardChain:
    """Several caps at once (for example this run's budget and the lifetime development cap, or a visitor's
    session cap and the daily public cap). A call is allowed only when every guard reserves it; a refusal
    by any guard releases the reservations already granted, at zero cost, since no call was made."""

    def __init__(self, *guards: SpendGuard) -> None:
        if not guards:
            raise ValueError("a guard chain needs at least one guard")
        self.guards = guards

    def status(self) -> SpendStatus:
        statuses = [g.status() for g in self.guards]
        problem = next((s.problem for s in statuses if s.problem), None)
        tightest = min(statuses, key=lambda s: s.remaining)
        return SpendStatus(tightest.cap, tightest.settled, tightest.reserved, tightest.period, problem)

    def reserve(self, amount: Decimal, purpose: str) -> ChainReservation | None:
        granted: list[tuple[SpendGuard, Reservation]] = []
        for guard in self.guards:
            reservation = guard.reserve(amount, purpose)
            if reservation is None:
                for earlier, held in granted:
                    earlier.settle(held, Decimal("0"))
                return None
            granted.append((guard, reservation))
        return ChainReservation(tuple(r for _, r in granted))

    def settle(self, reservation: ChainReservation, actual: Decimal | None) -> Decimal:
        booked = [g.settle(r, actual) for g, r in zip(self.guards, reservation.parts)]
        return max(booked)
