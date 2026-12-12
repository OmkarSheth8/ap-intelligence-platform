"""An invoice whose printed total the extraction reports only as the amount due.

A model may read "TOTAL DUE $1,721.52" into ``totals.amount_due`` and report ``totals.total`` absent; the
confidence check requires the total. The amount due may establish the invoice total only when every one of
these holds:
- it is verified on its page, next to a label that names a total ("TOTAL DUE", "Invoice Total");
- the printed subtotal, tax, freight and other charges, each verified, add up to it exactly;
- no deduction is reported and no payment, credit, deposit, discount or other adjustment is printed;
- no other printed total differs from it.
Otherwise the extraction stays LOW, and the reason says which condition failed. Every document here is
synthetic; nothing reaches the API.
"""

from decimal import Decimal

from apfi.extract.arithmetic import check_document
from apfi.extract.confidence import amount_due_as_total, assess
from apfi.extract.grounding import ground_document
from apfi.extract.intake import IntakeLimits, intake_file
from apfi.extract.signals import scan_signals
from apfi.models.extraction import ExtractedDocument
from helpers.extract import INVOICE_LINES, credit_note, credit_output, invoice_output, make_pdf, pv

LIMITS = IntakeLimits(max_file_mb=20, max_pages=40, max_documents=100, min_chars_per_page=25)
TOL = Decimal("0.01")
HEADER = INVOICE_LINES[:11]            # vendor, address, tax ID, title, number, date, terms, bill-to, cost center, PO, heads
ITEMS = INVOICE_LINES[11:14]           # screws 1,300.00; brackets 219.00; delivery 75.00
STANDARD_TOTALS = ["Subtotal $1,594.00", "Sales Tax 8.0% $127.52"]


def verify(path, output: dict):
    intake = intake_file(path, LIMITS)
    doc = ExtractedDocument.model_validate(output)
    grounding = ground_document(intake, doc, scan_signals(intake), min_chars_per_page=25)
    arithmetic = check_document(doc, line_tolerance=TOL, percentage_tolerance=TOL)
    return intake, doc, grounding, arithmetic, assess(intake, doc, grounding, arithmetic)


def due_only(amount: str, evidence: str, **totals) -> dict:
    """The model's output for these invoices: the total reported absent, the printed total as the amount due."""
    return invoice_output(totals={"total": pv(), "amount_due": pv(amount, 1, evidence), **totals})


def stand_in_reasons(confidence) -> list[str]:
    return [r for r in confidence.reasons if "cannot stand in" in r]


# ------------------------------------------------------------------ established


def test_total_due_reported_only_as_the_amount_due_establishes_the_total(tmp_path):
    """subtotal + tax = TOTAL DUE, nothing deducted, no other total."""
    path = make_pdf(tmp_path / "due.pdf", [HEADER + ITEMS + STANDARD_TOTALS + ["TOTAL DUE $1,721.52"]])
    *_, confidence = verify(path, due_only("$1,721.52", "TOTAL DUE $1,721.52"))
    assert confidence.level == "MEDIUM", confidence.reasons
    assert not confidence.by_source("extraction") and not confidence.by_source("document")
    note = " ".join(confidence.by_source("review"))
    assert "amount due 1721.52 is the invoice total" in note and "'TOTAL DUE'" in note
    assert "1594.00" in note and "127.52" in note and "1721.52" in note


def test_freight_and_other_charges_in_the_totals_area_reconcile_too(tmp_path):
    lines = HEADER + ITEMS[:2] + ["Subtotal $1,519.00", "Freight $75.00", "Fuel surcharge $25.00",
                                  "Sales Tax 8.0% $121.52", "TOTAL DUE $1,740.52"]
    path = make_pdf(tmp_path / "charges.pdf", [lines])
    out = due_only("$1,740.52", "TOTAL DUE $1,740.52", subtotal=pv("$1,519.00", 1), tax_amount=pv("$121.52", 1),
                   freight_or_delivery=pv("$75.00", 1),
                   other_charges=[{"label": "Fuel surcharge", "amount": pv("$25.00", 1)}])
    out["line_items"] = out["line_items"][:2]
    *_, confidence = verify(path, out)
    assert confidence.level == "MEDIUM", confidence.reasons
    assert any("is the invoice total" in r for r in confidence.by_source("review"))


# ------------------------------------------------------- the amount due differs from the total


def test_a_deposit_makes_the_amount_due_differ_from_the_total(tmp_path):
    lines = HEADER + ITEMS + STANDARD_TOTALS + ["Less deposit received ($500.00)", "TOTAL DUE $1,221.52"]
    path = make_pdf(tmp_path / "deposit.pdf", [lines])
    # The deposit not reported at all: the printed subtotal and tax do not add up to the amount due.
    *_, confidence = verify(path, due_only("$1,221.52", "TOTAL DUE $1,221.52"))
    assert confidence.level == "LOW"
    assert any("do not add up" in r for r in stand_in_reasons(confidence)), confidence.reasons
    # The deposit reported as a negative charge: the sum then holds, but a deduction is never a total.
    out = due_only("$1,221.52", "TOTAL DUE $1,221.52",
                   other_charges=[{"label": "Less deposit received", "amount": pv("($500.00)", 1)}])
    *_, confidence = verify(path, out)
    assert confidence.level == "LOW"
    assert any("deduction" in r for r in stand_in_reasons(confidence)), confidence.reasons


def test_a_payment_applied_with_both_totals_reported_keeps_the_existing_check(tmp_path):
    """The amount due legitimately differs from the invoice total; the total stays the governing amount."""
    lines = HEADER + ITEMS + STANDARD_TOTALS + ["Invoice Total $1,721.52", "Payment received ($721.52)",
                                                "Balance Due $1,000.00"]
    path = make_pdf(tmp_path / "paid.pdf", [lines])
    out = invoice_output(totals={"total": pv("$1,721.52", 1, "Invoice Total $1,721.52"),
                                 "amount_due": pv("$1,000.00", 1, "Balance Due $1,000.00")})
    intake, doc, grounding, arithmetic, confidence = verify(path, out)
    assert amount_due_as_total(intake, doc, grounding, arithmetic) is None        # a total was reported
    assert confidence.level == "LOW" and any("payments or credits applied" in r for r in confidence.reasons)
    assert not any("is the invoice total" in r or "cannot stand in" in r for r in confidence.reasons)


def test_another_printed_total_contradicts_the_amount_due(tmp_path):
    lines = HEADER + ITEMS + STANDARD_TOTALS + ["TOTAL DUE $1,721.52", "Invoice Total $1,821.52"]
    path = make_pdf(tmp_path / "two_totals.pdf", [lines])
    *_, confidence = verify(path, due_only("$1,721.52", "TOTAL DUE $1,721.52"))
    assert confidence.level == "LOW"
    assert any("another total is printed" in r and "1,821.52" in r for r in stand_in_reasons(confidence)), \
        confidence.reasons


def test_a_printed_adjustment_blocks_even_when_the_amounts_add_up(tmp_path):
    lines = HEADER + ITEMS + STANDARD_TOTALS + ["TOTAL DUE $1,721.52", "Early payment discount 2% if paid in 10 days"]
    path = make_pdf(tmp_path / "discount.pdf", [lines])
    *_, confidence = verify(path, due_only("$1,721.52", "TOTAL DUE $1,721.52"))
    assert confidence.level == "LOW"
    assert any("adjustment is printed" in r for r in stand_in_reasons(confidence)), confidence.reasons


# ---------------------------------------------------------------- not proven


def test_a_label_that_does_not_name_a_total_is_not_enough(tmp_path):
    path = make_pdf(tmp_path / "balance.pdf", [HEADER + ITEMS + STANDARD_TOTALS + ["BALANCE DUE $1,721.52"]])
    *_, confidence = verify(path, due_only("$1,721.52", "BALANCE DUE $1,721.52"))
    assert confidence.level == "LOW"
    assert any("does not name a total" in r for r in stand_in_reasons(confidence)), confidence.reasons


def test_an_amount_due_not_printed_is_not_used(tmp_path):
    path = make_pdf(tmp_path / "typo.pdf", [HEADER + ITEMS + STANDARD_TOTALS + ["TOTAL DUE $1,721.52"]])
    *_, confidence = verify(path, due_only("$1,712.52", "TOTAL DUE $1,712.52"))
    assert confidence.level == "LOW"
    assert any("not verified" in r for r in stand_in_reasons(confidence)), confidence.reasons


def test_without_a_printed_subtotal_nothing_reconciles(tmp_path):
    path = make_pdf(tmp_path / "no_subtotal.pdf", [HEADER + ITEMS[:1] + ["TOTAL DUE $1,300.00"]])
    out = due_only("$1,300.00", "TOTAL DUE $1,300.00", subtotal=pv(), tax_amount=pv(), tax_rate=pv())
    out["line_items"] = out["line_items"][:1]
    *_, confidence = verify(path, out)
    assert confidence.level == "LOW"
    assert any("no subtotal" in r for r in stand_in_reasons(confidence)), confidence.reasons


def test_credit_notes_and_reported_totals_are_out_of_scope(tmp_path):
    intake, doc, grounding, arithmetic, confidence = verify(credit_note(tmp_path), credit_output())
    assert amount_due_as_total(intake, doc, grounding, arithmetic) is None
    path = make_pdf(tmp_path / "std.pdf", [HEADER + ITEMS + STANDARD_TOTALS + ["TOTAL DUE $1,721.52"]])
    intake, doc, grounding, arithmetic, confidence = verify(path, invoice_output())
    assert amount_due_as_total(intake, doc, grounding, arithmetic) is None and confidence.level == "HIGH"
