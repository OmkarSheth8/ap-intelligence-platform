"""Normalization: printed strings become exact typed facts once, and nothing is guessed."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from apfi.models.extraction import ExtractedDocument
from apfi.workflow.facts import build_facts, currency_of, parse_amount, parse_quantity, parse_rate
from helpers.extract import credit_output, invoice_output, line, pv

D = Decimal


def facts_of(output: dict):
    return build_facts(ExtractedDocument.model_validate(output))


@pytest.mark.parametrize("text, amount, currency", [
    ("$1,234.56", D("1234.56"), None), ("1234.5", D("1234.5"), None), ("(47.00)", D("-47.00"), None),
    ("-$2,160.00", D("-2160.00"), None), ("EUR 2,900.00", D("2900.00"), "EUR"), ("2,900.00 EUR", D("2900.00"), "EUR"),
    ("US$ 10.00", D("10.00"), "USD"), ("€15.20", D("15.20"), "EUR"), ("", None, None), (None, None, None),
    ("about forty dollars", None, None),
])
def test_amounts(text, amount, currency):
    assert parse_amount(text) == (amount, currency)


def test_amounts_are_decimal_never_float():
    value, _ = parse_amount("$0.10")
    assert isinstance(value, Decimal) and value * 3 == D("0.30")


@pytest.mark.parametrize("text, expected", [("1,000", D("1000")), ("12", D("12")), ("2.5", D("2.5")),
                                            ("12 EA", None), ("", None), (None, None)])
def test_quantities(text, expected):
    assert parse_quantity(text) == expected


@pytest.mark.parametrize("text, expected", [("7.30%", D("0.0730")), ("8.3%", D("0.083")), ("0.073", D("0.073")),
                                            ("7.3", D("0.073")), ("rate", None), (None, None)])
def test_rates(text, expected):
    assert parse_rate(text) == expected


@pytest.mark.parametrize("text, code", [("USD", "USD"), ("usd", "USD"), ("US Dollars", "USD"), ("€", "EUR"),
                                        ("Euros", "EUR"), ("credits", None), (None, None)])
def test_currencies(text, code):
    assert currency_of(text) == code


def test_a_standard_invoice_becomes_typed_facts():
    f = facts_of(invoice_output())
    assert (f.doc_type, f.is_bill, f.vendor_name, f.vendor_tax_id) == \
        ("invoice", True, "Talbrook Fastener Supply Co.", "91-4471203")
    assert (f.invoice_number, f.normalized_number, f.core_number) == ("TFS-55120", "TFS55120", "55120")
    assert (f.invoice_date, f.terms_days, f.due_date) == (date(2026, 10, 14), 30, None)
    assert (f.subtotal, f.tax, f.tax_rate, f.total) == (D("1594.00"), D("127.52"), D("0.08"), D("1721.52"))
    assert f.po_numbers == ["PO-2026-9001"] and f.cost_center == "CC-410"
    assert [(li.quantity, li.unit_price, li.amount, li.category) for li in f.lines] == [
        (D("40"), D("32.50"), D("1300.00"), "product"), (D("12"), D("18.25"), D("219.00"), "product"),
        (None, None, D("75.00"), "delivery")]
    assert f.effective_currency == "USD" and f.problems == []


def test_a_credit_note_total_is_negative_and_its_original_invoice_is_kept_once():
    f = facts_of(credit_output())
    assert f.doc_type == "credit_note" and f.total == D("-140.40")
    assert f.original_invoice_refs == ["TFS-55120"]


def test_a_credit_printed_without_a_minus_sign_is_still_negative():
    out = credit_output()
    out["credit"]["total_credit"] = pv("$140.40", 1)
    assert facts_of(out).total == D("-140.40")


def test_unreadable_values_stay_none_and_are_reported():
    f = facts_of(invoice_output(identification={"document_date": pv("sometime in October", 1)},
                                totals={"total": pv("one thousand", 1)}))
    assert f.invoice_date is None and f.total is None
    assert any("invoice date" in p for p in f.problems) and any("total" in p for p in f.problems)


def test_a_foreign_currency_is_recognized_from_the_amounts():
    f = facts_of(invoice_output(totals={"subtotal": pv("EUR 2,900.00", 1), "tax_amount": pv(), "tax_rate": pv(),
                                        "total": pv("EUR 2,900.00", 1)},
                                line_items=[line("Calibration", "1", None, "EUR 2,900.00", "EUR 2,900.00")]))
    assert f.currency == "EUR" and f.effective_currency == "EUR"


def test_mixed_currencies_are_a_problem():
    f = facts_of(invoice_output(totals={"currency": pv("USD", 1), "total": pv("EUR 1,721.52", 1)}))
    assert any("more than one currency" in p for p in f.problems)


def test_the_amount_due_stands_in_only_when_no_total_is_printed():
    f = facts_of(invoice_output(totals={"total": pv(), "amount_due": pv("$1,721.52", 1)}))
    assert f.total == D("1721.52")


def test_payment_change_requests_and_flags_are_carried():
    out = invoice_output()
    out["vendor"]["payment_change_requests"] = [{"kind": "bank_details_change", "text": "new account ending 7731",
                                                 "page": 1}]
    out["vendor"]["bank_number_ending"] = "7731"
    out["identification"]["is_revised"] = True
    f = facts_of(out)
    assert f.payment_change_requested and f.bank_last4 == "7731" and f.flags == ["revised"]


@pytest.mark.parametrize("printed", ["Not applicable", "N/A", "n.a.", "None", "NOT APPLICABLE", "-", "TBD"])
def test_a_reference_printed_as_absent_is_no_reference(printed):
    output = invoice_output()
    output["customer"]["references"][0]["value"] = pv(printed, 1, f"PO Number: {printed}")
    assert facts_of(output).po_numbers == []


def test_a_real_reference_is_kept():
    assert facts_of(invoice_output()).po_numbers == ["PO-2026-9001"]
