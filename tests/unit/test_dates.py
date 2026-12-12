"""Printed dates, terms, service periods and the posting-period rule (POL-CLOSE 1.3)."""

from __future__ import annotations

from datetime import date

import pytest

from apfi.dates import (
    DateParseError, months_covered, parse_printed_date, parse_service_period, period_bounds, period_of,
    posting_date, terms_days, try_date,
)


@pytest.mark.parametrize("text, expected", [
    ("12/04/2026", date(2026, 12, 4)), ("12-04-2026", date(2026, 12, 4)), ("12.04.26", date(2026, 12, 4)),
    ("2026-12-04", date(2026, 12, 4)), ("2026-12-04T00:00:00", date(2026, 12, 4)),
    ("December 4, 2026", date(2026, 12, 4)), ("Dec 4 2026", date(2026, 12, 4)), ("Dec. 4th, 2026", date(2026, 12, 4)),
    ("4 December 2026", date(2026, 12, 4)), ("Sept 30, 2026", date(2026, 9, 30)),
])
def test_printed_dates(text, expected):
    assert parse_printed_date(text) == expected


@pytest.mark.parametrize("text", ["13/04/2026", "02/30/2026", "Smarch 4, 2026", "next Tuesday", "", None, "2026"])
def test_dates_that_cannot_be_read_exactly_are_refused(text):
    with pytest.raises(DateParseError):
        parse_printed_date(text)
    assert try_date(text) is None


def test_a_day_first_numeric_date_is_never_swapped():
    """25/12/2026 cannot be month/day; it is refused rather than read as December 25."""
    assert try_date("25/12/2026") is None


@pytest.mark.parametrize("text, days", [("Net 30", 30), ("2% 10 Net 45", 45), ("net30", 30),
                                        ("Due on receipt", 0), ("Payable on receipt", 0), ("COD", None), (None, None)])
def test_terms(text, days):
    assert terms_days(text) == days


@pytest.mark.parametrize("text, expected", [
    ("01/01/2027 to 12/31/2027", (date(2027, 1, 1), date(2027, 12, 31))),
    ("November 1, 2026 to November 30, 2026", (date(2026, 11, 1), date(2026, 11, 30))),
    ("11/01/2026 - 11/30/2026", (date(2026, 11, 1), date(2026, 11, 30))),
    ("October 2026", (date(2026, 10, 1), date(2026, 10, 31))),
    ("12/31/2027 to 01/01/2027", None), ("the coming year", None), ("", None),
])
def test_service_periods(text, expected):
    assert parse_service_period(text) == expected


def test_period_helpers():
    assert period_of(date(2026, 2, 9)) == "2026-02"
    assert period_bounds("2026-02") == (date(2026, 2, 1), date(2026, 2, 28))
    assert months_covered(date(2027, 1, 1), date(2027, 12, 31)) == 12
    assert months_covered(date(2026, 11, 1), date(2026, 11, 30)) == 1


PERIODS = {"2026-09": "closed", "2026-10": "closed", "2026-11": "open", "2026-12": "open"}


def test_an_open_period_keeps_the_invoice_date():
    result = posting_date(date(2026, 11, 20), PERIODS)
    assert (result.posting_date, result.period, result.moved) == (date(2026, 11, 20), "2026-11", False)


def test_a_closed_period_moves_to_the_first_day_of_the_earliest_open_period():
    result = posting_date(date(2026, 9, 14), PERIODS)
    assert (result.posting_date, result.period, result.moved) == (date(2026, 11, 1), "2026-11", True)
    assert "closed" in result.note


def test_no_open_period_after_the_date_means_no_posting_date():
    assert posting_date(date(2027, 1, 5), PERIODS) is None
