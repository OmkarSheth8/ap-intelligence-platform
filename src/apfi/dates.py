"""Printed dates, payment terms, service periods and accounting periods.

Accounting dates come from documents and the ledger's period table, never from the system clock: the demo
runs "as of" a fixed date (``settings.app.demo_as_of``).

Printed numeric dates are read as month/day/year (US vendors; recorded assumption). A numeric date whose
first part is over 12 cannot be month/day and is refused rather than silently swapped.
"""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import date, timedelta


class DateParseError(ValueError):
    """A printed date could not be read exactly."""


_MONTHS = {name.lower(): i for i, name in enumerate(calendar.month_name) if name}
_MONTHS.update({name.lower(): i for i, name in enumerate(calendar.month_abbr) if name})
_MONTHS["sept"] = 9
_NUMERIC = re.compile(r"^\s*(\d{1,2})[/.-](\d{1,2})[/.-](\d{4}|\d{2})\s*$")
_ISO = re.compile(r"^\s*(\d{4})-(\d{2})-(\d{2})(?:[T ][\d:.]+Z?)?\s*$")
_LONG = re.compile(r"^\s*([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\s*$")
_DAY_FIRST_LONG = re.compile(r"^\s*(\d{1,2})\s+([A-Za-z]{3,9})\.?,?\s+(\d{4})\s*$")
_MONTH_YEAR = re.compile(r"^\s*([A-Za-z]{3,9})\.?\s+(\d{4})\s*$")
_NET = re.compile(r"\bnet\s*(\d{1,3})\b", re.I)
_DUE_ON_RECEIPT = re.compile(r"\b(due\s+(up)?on\s+receipt|payable\s+on\s+receipt|immediate)\b", re.I)


def _build(year: int, month: int, day: int, original: str) -> date:
    try:
        return date(year, month, day)
    except ValueError as exc:
        raise DateParseError(f"not a calendar date: {original!r}") from exc


def _month(name: str, original: str) -> int:
    month = _MONTHS.get(name.lower().rstrip("."))
    if month is None:
        raise DateParseError(f"unknown month in {original!r}")
    return month


def parse_printed_date(text: str | None) -> date:
    """Read a printed date: 12/04/2026, 12-04-2026, 2026-12-04, December 4, 2026, Dec 4 2026, 4 December 2026."""
    if not text or not text.strip():
        raise DateParseError("no date")
    if m := _ISO.match(text):
        return _build(int(m[1]), int(m[2]), int(m[3]), text)
    if m := _NUMERIC.match(text):
        month, day, year = int(m[1]), int(m[2]), int(m[3])
        if len(m[3]) == 2:
            year += 2000
        if month > 12:
            raise DateParseError(f"{text!r} is not month/day/year")
        return _build(year, month, day, text)
    if m := _LONG.match(text):
        return _build(int(m[3]), _month(m[1], text), int(m[2]), text)
    if m := _DAY_FIRST_LONG.match(text):
        return _build(int(m[3]), _month(m[2], text), int(m[1]), text)
    raise DateParseError(f"unrecognized date: {text!r}")


def try_date(text: str | None) -> date | None:
    try:
        return parse_printed_date(text)
    except DateParseError:
        return None


def terms_days(text: str | None) -> int | None:
    """Days from printed terms: "Net 30" -> 30, "2% 10 Net 30" -> 30, "Due on receipt" -> 0."""
    if not text:
        return None
    if m := _NET.search(text):
        return int(m[1])
    if _DUE_ON_RECEIPT.search(text):
        return 0
    return None


_RANGE_SPLIT = re.compile(r"\s*(?:\bto\b|\bthrough\b|\bthru\b|–|—|\s-\s)\s*", re.I)


def parse_service_period(text: str | None) -> tuple[date, date] | None:
    """A printed service period as (first day, last day), or None when it is not clearly one.

    Reads a range of two printed dates ("01/01/2027 to 12/31/2027", "November 1, 2026 to November 30, 2026")
    or a whole month ("October 2026"). Anything else returns None: a period that cannot be read exactly is
    never guessed.
    """
    if not text or not text.strip():
        return None
    parts = _RANGE_SPLIT.split(text.strip())
    if len(parts) == 2:
        start, end = try_date(parts[0]), try_date(parts[1])
        if start and end and start <= end:
            return start, end
        return None
    if m := _MONTH_YEAR.match(text):
        try:
            month = _month(m[1], text)
        except DateParseError:
            return None
        year = int(m[2])
        return date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])
    return None


def months_covered(start: date, end: date) -> int:
    return (end.year - start.year) * 12 + end.month - start.month + 1


def period_of(value: date) -> str:
    return f"{value.year:04d}-{value.month:02d}"


def period_bounds(period: str) -> tuple[date, date]:
    year, month = int(period[:4]), int(period[5:7])
    return date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])


def add_days(value: date, days: int) -> date:
    return value + timedelta(days=days)


@dataclass(frozen=True)
class PostingDate:
    posting_date: date
    period: str
    moved: bool
    note: str


def posting_date(invoice_date: date, periods: dict[str, str]) -> PostingDate | None:
    """POL-CLOSE 1.3: the invoice date when its period is open; otherwise the first day of the earliest open
    period after it. ``periods`` maps "YYYY-MM" to "open"/"closed". None when no open period exists."""
    own = period_of(invoice_date)
    if periods.get(own) == "open":
        return PostingDate(invoice_date, own, False, "")
    later_open = sorted(p for p, status in periods.items() if status == "open" and p > own)
    if not later_open:
        return None
    first, _ = period_bounds(later_open[0])
    reason = "closed" if own in periods else "outside the ledger's periods"
    return PostingDate(first, later_open[0], True,
                       f"invoice date {invoice_date.isoformat()} falls in {own} ({reason}); posted on "
                       f"{first.isoformat()}, the first day of the earliest open period")
