"""The fail-closed spending guard (no original test): reserve the worst case first, settle the actual cost.

Every ledger here is a temporary file. Amounts are Decimal; the ledger stores integer micro-dollars.
"""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import closing
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

import apfi.security.spend as spend
from apfi.security.spend import SpendGuard, from_micro, to_micro

D = Decimal


@pytest.fixture
def ledger(tmp_path):
    return tmp_path / "spend" / "ledger.db"


def rows(ledger):
    with closing(sqlite3.connect(ledger)) as conn:
        return conn.execute("SELECT state, reserved_micro, actual_micro, purpose, period FROM spend "
                            "ORDER BY rowid").fetchall()


def test_reserve_then_settle_records_the_actual_cost(ledger):
    guard = SpendGuard(ledger, D("1.00"))
    reservation = guard.reserve(D("0.25"), "extraction 0123abcd")
    assert reservation is not None and reservation.amount == D("0.250000") and reservation.period == "lifetime"
    status = guard.status()
    assert (status.settled, status.reserved, status.remaining, status.problem) == (D("0"), D("0.25"), D("0.75"), None)
    assert guard.settle(reservation, D("0.0123")) == D("0.012300")
    status = guard.status()
    assert (status.settled, status.reserved, status.remaining) == (D("0.0123"), D("0"), D("0.9877"))
    assert rows(ledger) == [("settled", 250000, 12300, "extraction 0123abcd", "lifetime")]


def test_a_reservation_is_refused_when_settled_plus_reserved_plus_new_would_exceed_the_cap(ledger):
    guard = SpendGuard(ledger, "1.00")
    guard.settle(guard.reserve(D("0.50"), "a"), D("0.40"))          # settled 0.40
    assert guard.reserve(D("0.30"), "b") is not None                 # open 0.30
    assert guard.reserve(D("0.31"), "c") is None                     # 0.40 + 0.30 + 0.31 = 1.01
    assert guard.reserve(D("0.30"), "d") is not None                 # exactly the cap is allowed
    assert guard.reserve(D("0.000001"), "e") is None
    assert guard.status().remaining == D("0")
    assert [r[0] for r in rows(ledger)] == ["settled", "reserved", "reserved"]   # refusals leave no row


def test_an_unsettled_reservation_keeps_counting(ledger):
    """A crash between reserve and settle never frees the money: the guard fails closed."""
    SpendGuard(ledger, "1.00").reserve(D("0.60"), "the process stopped before settling")
    restarted = SpendGuard(ledger, "1.00")
    assert restarted.status().reserved == D("0.60")
    assert restarted.reserve(D("0.50"), "x") is None
    assert restarted.reserve(D("0.40"), "fits") is not None


def test_settling_an_unknown_cost_books_the_reserved_worst_case(ledger):
    guard = SpendGuard(ledger, "1.00")
    reservation = guard.reserve(D("0.30"), "a timeout")
    assert guard.settle(reservation, None) == D("0.300000")
    status = guard.status()
    assert (status.settled, status.reserved) == (D("0.30"), D("0"))


def test_a_reservation_settles_once(ledger):
    guard = SpendGuard(ledger, "1.00")
    reservation = guard.reserve(D("0.30"), "once")
    guard.settle(reservation, D("0.10"))
    guard.settle(reservation, D("0.20"))                             # a second settle changes nothing
    assert guard.status().settled == D("0.10") and len(rows(ledger)) == 1


@pytest.mark.parametrize("cap", [D("0"), "0", "0.00", D("-0"), -1, D("-0.01"), "-1.00", D("NaN"), D("sNaN"),
                                 D("Infinity"), "NaN", "Infinity", 1.0, 0.5, None, True, "", " ", "abc", "1e3",
                                 [1], {"usd": 1}])
def test_a_zero_negative_or_invalid_cap_refuses_everything(ledger, cap):
    guard = SpendGuard(ledger, cap)
    assert guard.problem
    assert guard.reserve(D("0.000001"), "x") is None and guard.reserve(D("0"), "y") is None
    status = guard.status()
    assert status.problem and status.remaining == D("0")
    assert not ledger.exists()                                       # refused before anything was written


@pytest.mark.parametrize("amount", [0.01, "0.01", 1, None, D("NaN"), D("Infinity"), D("-0.01")])
def test_a_reservation_amount_that_is_not_a_finite_non_negative_decimal_is_refused(ledger, amount):
    guard = SpendGuard(ledger, "1.00")
    assert guard.reserve(amount, "x") is None
    assert guard.status().reserved == D("0")


def test_a_missing_or_unusable_ledger_refuses(tmp_path):
    none = SpendGuard(None, "1.00")
    assert none.problem == "no spending ledger is configured" and none.reserve(D("0.01"), "x") is None
    assert none.status().remaining == D("0")
    folder = tmp_path / "a_folder"
    folder.mkdir()
    garbage = tmp_path / "garbage.db"
    garbage.write_bytes(b"this is not a SQLite database at all, just bytes" * 100)
    for path in (folder, garbage):
        guard = SpendGuard(path, "1.00")
        assert guard.reserve(D("0.01"), "x") is None, path
        status = guard.status()
        assert "cannot be read" in status.problem and status.remaining == D("0"), path


def test_only_lifetime_and_daily_periods_exist(ledger):
    with pytest.raises(ValueError):
        SpendGuard(ledger, "1.00", period="monthly")


class _Clock(datetime):
    current = datetime(2026, 12, 1, 22, 0, tzinfo=timezone.utc)

    @classmethod
    def now(cls, tz=None):
        return cls.current if tz is None else cls.current.astimezone(tz)


def test_the_daily_period_separates_utc_days(ledger, monkeypatch):
    monkeypatch.setattr(spend, "datetime", _Clock)
    monkeypatch.setattr(_Clock, "current", datetime(2026, 12, 1, 22, 0, tzinfo=timezone.utc))
    guard = SpendGuard(ledger, "0.10", period="daily")
    yesterday = guard.reserve(D("0.10"), "day one")
    assert yesterday.period == "2026-12-01" and guard.reserve(D("0.01"), "over") is None
    # 23:30 on 1 December at UTC-8 is already 2 December in UTC: a new budget.
    monkeypatch.setattr(_Clock, "current", datetime(2026, 12, 1, 23, 30, tzinfo=timezone(timedelta(hours=-8))))
    status = guard.status()
    assert (status.period, status.settled, status.reserved) == ("2026-12-02", D("0"), D("0"))
    today = guard.reserve(D("0.10"), "day two")
    assert today.period == "2026-12-02" and guard.reserve(D("0.01"), "over") is None
    guard.settle(yesterday, D("0.04"))                               # settles into its own day
    assert guard.status().settled == D("0")
    monkeypatch.setattr(_Clock, "current", datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc))
    status = guard.status()
    assert (status.settled, status.reserved, status.remaining) == (D("0.04"), D("0"), D("0.06"))


def test_concurrent_reservations_from_many_threads_never_exceed_the_cap(ledger):
    allowed, attempts, each = 5, 40, D("0.01")
    cap = each * allowed
    SpendGuard(ledger, cap).status()                                 # create the ledger first
    barrier = threading.Barrier(attempts)
    granted, errors = [], []
    lock = threading.Lock()

    def worker(number: int) -> None:
        try:
            guard = SpendGuard(ledger, cap)                          # one guard per session, one shared ledger
            barrier.wait(timeout=30)
            reservation = guard.reserve(each, f"thread {number}")
            if reservation is not None:
                with lock:
                    granted.append(reservation)
        except Exception as exc:  # noqa: BLE001 - reported below
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(attempts)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    assert errors == [] and not any(t.is_alive() for t in threads)
    assert len(granted) == allowed
    assert SpendGuard(ledger, cap).status().reserved == cap
    assert len(rows(ledger)) == allowed


_CHILD = """
import sys, time
from decimal import Decimal
from pathlib import Path
from apfi.security.spend import SpendGuard

ledger, go, cap, attempts = Path(sys.argv[1]), Path(sys.argv[2]), Decimal(sys.argv[3]), int(sys.argv[4])
guard = SpendGuard(ledger, cap)
Path(sys.argv[5]).write_text("ready", encoding="utf-8")
deadline = time.monotonic() + 60
while not go.exists() and time.monotonic() < deadline:      # every process starts at the same moment
    time.sleep(0.001)
print(sum(guard.reserve(Decimal("0.000001"), "process") is not None for _ in range(attempts)))
"""


def _race(folder, root, *, processes: int, attempts: int, allowed: int) -> int:
    """``processes`` processes released at the same moment, each making ``attempts`` one-micro-dollar
    reservations against one ledger with room for ``allowed``. Returns how many were granted."""
    folder.mkdir()
    ledger, script, go = folder / "ledger.db", folder / "child.py", folder / "go"
    cap = D("0.000001") * allowed
    script.write_text(_CHILD, encoding="utf-8")
    SpendGuard(ledger, cap).status()
    env = {k: v for k, v in os.environ.items() if k != "OPENAI_API_KEY"}
    env["PYTHONPATH"] = str(root / "src")
    ready = [folder / f"ready-{n}" for n in range(processes)]
    children = [subprocess.Popen([sys.executable, str(script), str(ledger), str(go), str(cap), str(attempts),
                                  str(flag)], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                for flag in ready]
    deadline = time.monotonic() + 60
    while not all(flag.exists() for flag in ready) and time.monotonic() < deadline:
        time.sleep(0.005)
    go.write_text("go", encoding="utf-8")
    results = [child.communicate(timeout=120) for child in children]
    assert all(child.returncode == 0 for child in children), [err for _, err in results]
    status = SpendGuard(ledger, cap).status()
    assert status.reserved <= cap and len(rows(ledger)) <= allowed          # never beyond the cap
    return sum(int(out.strip()) for out, _ in results)


def test_concurrent_reservations_from_several_processes_serialize_on_the_ledger(tmp_path, root):
    """Separate processes share no Python lock: only BEGIN IMMEDIATE on the ledger serializes them."""
    # Exactly enough room for every attempt: contention never causes a refusal (each waits its turn).
    assert _race(tmp_path / "exact", root, processes=4, attempts=100, allowed=400) == 400
    # Twice as many attempts as there is room for: the cap is filled exactly, never exceeded.
    assert _race(tmp_path / "over", root, processes=4, attempts=100, allowed=200) == 200


def test_costs_round_up_to_the_next_micro_dollar(ledger):
    assert to_micro(D("0")) == 0
    assert to_micro(D("0.0000001")) == 1
    assert to_micro(D("0.000001")) == 1
    assert to_micro(D("0.0000011")) == 2
    assert to_micro(D("1.2345670001")) == 1234568
    assert from_micro(1234567) == D("1.234567")
    guard = SpendGuard(ledger, "0.000003")
    tiny = [guard.reserve(D("0.0000001"), f"tiny {n}") for n in range(4)]
    assert [r is not None for r in tiny] == [True, True, True, False]  # each counts as a whole micro-dollar
    assert tiny[0].amount == D("0.000001")
    assert guard.settle(tiny[0], D("0.0000004")) == D("0.000001")
    assert guard.status().settled == D("0.000001")


# ------------------------------------------------------------- regression: rounding and double settlement


def test_the_cap_is_rounded_down_so_rounding_never_raises_what_may_be_spent(ledger):
    guard = SpendGuard(ledger, D("0.0000019"))                     # less than two micro-dollars
    assert guard.reserve(D("0.000001"), "a") is not None
    assert guard.reserve(D("0.000001"), "b") is None               # a second micro-dollar would pass 0.0000019


def test_settling_twice_books_nothing_the_second_time(ledger):
    guard = SpendGuard(ledger, D("1.00"))
    reservation = guard.reserve(D("0.20"), "a")
    assert guard.settle(reservation, D("0.05")) == D("0.050000")
    assert guard.settle(reservation, D("0.09")) == D("0")
    assert guard.status().settled == D("0.05")
