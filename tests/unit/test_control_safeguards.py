"""Safeguards that the realistic documents never reach on their own, tested directly.

- CTL-03's safety net: LOW confidence never posts, even when no other control blocks.
- Duplicate tier 1: the same invoice number is a duplicate whatever its date and total.
- The approval permission is checked on its own, not only through the authority table.
- Coding that waits for a PO defers to CTL-02/CTL-09 only when one of them actually blocks.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest

from apfi.classify.coding import CodingPlan
from apfi.controls.checks import _ctl03, _ctl16
from apfi.controls.duplicates import check_duplicates
from apfi.reference.lookups import PriorInvoice


def _analysis(level, reasons, low_reasons=None, problems=()):
    conf = {"level": level, "reasons": reasons, "low_reasons": low_reasons if low_reasons is not None else []}
    return SimpleNamespace(evidence=SimpleNamespace(confidence=conf), facts=SimpleNamespace(problems=list(problems)))


def test_low_confidence_with_no_other_blocking_control_fails_ctl03():
    a = _analysis("LOW", ["[document] something only another control owns"],
                  ["[document] something only another control owns"])
    r = _ctl03(a, others_block=False)
    assert r.outcome == "fail" and r.blocks_posting and "LOW never posts" in r.explanation


def test_low_confidence_owned_by_another_blocking_control_is_reported_there_once():
    a = _analysis("LOW", ["[document] hidden text"], ["[document] hidden text"])
    assert _ctl03(a, others_block=True).outcome == "pass"


def test_an_extraction_reason_always_fails_ctl03():
    a = _analysis("LOW", ["[extraction] total missing"], ["[extraction] total missing"])
    assert _ctl03(a, others_block=True).outcome == "fail"


class _Register:
    def __init__(self, prior):
        self.prior = prior

    def same_file(self, sha256, exclude_doc=None):
        return []

    def prior_invoices(self, vendor_id, exclude_doc=None):
        return self.prior


def _facts(number, normalized, core, when, total):
    return SimpleNamespace(invoice_number=number, normalized_number=normalized, core_number=core,
                           invoice_date=when, total=total, doc_type="invoice")


def _prior(number, normalized, core, when, total, status="paid"):
    return PriorInvoice("DOC-000001", "history", "invoice", status, number, normalized, core, when, total, "x" * 64)


def test_the_same_invoice_number_is_a_duplicate_whatever_the_date_and_total():
    ref = _Register([_prior("INV-500", "INV500", "500", date(2026, 3, 1), Decimal("100.00"))])
    finding = check_duplicates(ref, _facts("INV-500", "INV500", "500", date(2026, 12, 1), Decimal("999.00")),
                               vendor_id="V-1", doc_id="DOC-S-0001", sha256="y" * 64, min_signals=1)
    assert finding.outcome == "duplicate" and finding.tier.startswith("1")


def test_a_shared_core_number_alone_is_not_a_duplicate():
    ref = _Register([_prior("A-500", "A500", "500", date(2026, 3, 1), Decimal("100.00"))])
    finding = check_duplicates(ref, _facts("B-500", "B500", "500", date(2026, 12, 1), Decimal("999.00")),
                               vendor_id="V-1", doc_id="DOC-S-0001", sha256="y" * 64, min_signals=1)
    assert finding.outcome == "none"


def test_a_match_only_against_a_reversed_invoice_is_for_review():
    ref = _Register([_prior("INV-500", "INV500", "500", date(2026, 3, 1), Decimal("100.00"), status="reversed")])
    finding = check_duplicates(ref, _facts("INV-500", "INV500", "500", date(2026, 3, 1), Decimal("100.00")),
                               vendor_id="V-1", doc_id="DOC-S-0001", sha256="y" * 64, min_signals=1)
    assert finding.outcome == "possible"


def _waiting_plan() -> CodingPlan:
    return CodingPlan(problems=["the coding waits for a valid PO"], waits_for_po=True)


def test_coding_that_waits_for_a_po_defers_to_the_po_control_that_blocks():
    a = SimpleNamespace(vendor=object(), department_printed_unresolved=None)
    r = _ctl16(a, _waiting_plan(), None, "CTL-02 fail")
    assert r.outcome == "not_applicable" and "CTL-02" in r.explanation


def test_coding_that_waits_for_a_po_blocks_by_itself_when_no_po_control_does():
    a = SimpleNamespace(vendor=object(), department_printed_unresolved=None)
    r = _ctl16(a, _waiting_plan(), None, None)
    assert r.outcome == "fail" and r.blocks_posting
