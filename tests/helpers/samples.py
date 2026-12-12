"""What a correct extraction model would return for some demo samples, written by hand from the printed
documents (test data only), and a builder that runs them through the real deterministic verification.

These are mocked extractions. Results from them are workflow tests, never AI evaluation results.
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone

from apfi.extract.engine import DocumentOutcome, intake_limits, verify
from apfi.extract.intake import intake_file
from apfi.extract.signals import scan_signals
from apfi.models.extraction import ExtractedDocument, ExtractionRecord
from helpers.extract import doc_dict, line, pv

BILL_TO = "Corvane Instruments, Inc."


def ref(kind, label, value, page=1):
    return {"kind": kind, "label_as_printed": label, "value": pv(value, page, f"{label} {value}")}


SAMPLE_OUTPUTS = {
    "01_halvorsen_HAL-24871.pdf": lambda: doc_dict(
        identification={"title_as_printed": "INVOICE", "document_number": pv("HAL-24871", 1, "Invoice No: HAL-24871"),
                        "document_number_label": "Invoice No", "document_date": pv("12/04/2026", 1, "Invoice Date: 12/04/2026"),
                        "due_date": pv("01/03/2027", 1, "Due Date: 01/03/2027"), "terms": pv("Net 30", 1, "Terms: Net 30")},
        vendor={"name": pv("Halvorsen Precision Components, Inc.", 1), "tax_id": pv("00-3184427", 1, "Tax ID: 00-3184427"),
                "address_lines": ["PO Box 4471, Kettle Bend, MN 55998"], "bank_number_ending": "4416"},
        customer={"bill_to_name": pv(BILL_TO, 1), "references": [ref("purchase_order", "Customer PO:", "PO-2026-0412")]},
        line_items=[line("Aluminum sensor housing AH-310", "500", "EA", "$14.20", "$7,100.00", item_code="AH-310"),
                    line("Gasket kit GK-12", "200", "EA", "$2.35", "$470.00", item_code="GK-12")],
        totals={"subtotal": pv("$7,570.00", 1, "Subtotal $7,570.00"), "freight_or_delivery": pv("$85.00", 1),
                "tax_amount": pv("$0.00", 1), "total": pv("$7,655.00", 1, "TOTAL DUE $7,655.00")}),
    "02_brightwater_vance_BV-2610.docx": lambda: doc_dict(
        identification={"title_as_printed": "INVOICE", "document_number": pv("BV-2610", 1, "Invoice No.  BV-2610"),
                        "document_date": pv("November 30, 2026", 1, "Invoice Date  November 30, 2026"),
                        "terms": pv("Net 30", 1, "Terms  Net 30")},
        vendor={"name": pv("Brightwater & Vance LLP", 1), "tax_id": pv("00-7714032", 1, "Tax ID: 00-7714032"),
                "bank_number_ending": "5521"},
        customer={"bill_to_name": pv(BILL_TO, 1), "attention_or_requester": "Attn: Marcus Hale, General Counsel",
                  "cost_center_or_department": pv("CC-300 Legal", 1, "Cost Center: CC-300 Legal"),
                  "references": [ref("contract_or_agreement", "Engagement:", "ENG-2026-004")],
                  "service_period": pv("November 1, 2026 to November 30, 2026", 1)},
        line_items=[line("Outside general counsel services, November 2026, flat monthly fee per engagement letter",
                         None, None, None, "$5,000.00", "professional_service")],
        totals={"subtotal": pv("$5,000.00", 1, "Subtotal  $5,000.00"), "total": pv("$5,000.00", 1, "TOTAL DUE  $5,000.00")}),
    "07_halvorsen_HAL-24903.xlsx": lambda: doc_dict(
        identification={"title_as_printed": "INVOICE", "document_number": pv("HAL-24903", 1, "HAL-24903"),
                        "document_date": pv("12/10/2026", 1, "12/10/2026"), "terms": pv("Net 30", 1, "Net 30")},
        vendor={"name": pv("HALVORSEN PRECISION COMPONENTS, INC.", 1), "tax_id": pv("00-3184427", 1),
                "bank_number_ending": "4416"},
        customer={"bill_to_name": pv(BILL_TO, 1)},
        line_items=[line("Stainless mounting bracket MB-44", "300", "EA", "$6.75", "$2,025.00", item_code="MB-44")],
        totals={"subtotal": pv("$2,025.00", 1), "tax_amount": pv("$0.00", 1), "total": pv("$2,025.00", 1)}),
    "08_lumenstack_LSA-2027-001.pdf": lambda: doc_dict(
        identification={"title_as_printed": "INVOICE", "document_number": pv("LSA-2027-001", 1, "Invoice Number: LSA-2027-001"),
                        "document_date": pv("12/01/2026", 1, "Invoice Date: 12/01/2026"),
                        "due_date": pv("12/31/2026", 1, "Due Date: 12/31/2026"), "terms": pv("Net 30", 1)},
        vendor={"name": pv("Lumenstack Analytics, Inc.", 1), "tax_id": pv("00-9043318", 1, "Tax ID 00-9043318"),
                "bank_number_ending": "7731",
                "bank_details_text": "please send all payments by ACH to Harborline Commercial Bank, account ending 7731.",
                "payment_change_requests": [{"kind": "bank_details_change", "page": 1,
                                             "text": "IMPORTANT: our banking details have changed."}]},
        customer={"bill_to_name": pv(BILL_TO, 1), "attention_or_requester": "Attn: Ravi Menon, Information Technology",
                  "references": [ref("contract_or_agreement", "Contract:", "CTR-2026-007")],
                  "service_period": pv("01/01/2027 to 12/31/2027", 1)},
        line_items=[line("Lumenstack Analytics Platform, Enterprise annual subscription (250 seats), 01/01/2027 to "
                         "12/31/2027", "1", None, "$36,000.00", "$36,000.00", "software_subscription")],
        totals={"subtotal": pv("$36,000.00", 1), "tax_amount": pv("$0.00", 1), "total": pv("$36,000.00", 1, "Total Due: $36,000.00")}),
    "03_northgate_10458.pdf": lambda: doc_dict(
        identification={"title_as_printed": "Invoice", "document_number": pv("10458", 1, "Invoice #: 10458"),
                        "document_date": pv("October 9, 2026", 1, "Date: October 9, 2026"),
                        "terms": pv("Net 30", 1, "Terms: Net 30.")},
        vendor={"name": pv("NORTHGATE OFFICE SUPPLY", 1), "address_lines": ["14 Commerce Row", "Alder Falls, CO 80599"]},
        customer={"bill_to_name": pv(BILL_TO, 1),
                  "references": [ref("customer_account_number", "Account:", "CORV-0071")]},
        line_items=[line("Toner cartridge, high yield (TC-650)", "12", "EA", "$64.95", "$779.40", item_code="TC-650"),
                    line("Copy paper, case of 10 reams (CP-500)", "15", "CS", "$21.80", "$327.00", item_code="CP-500"),
                    line("Hanging file folders, box of 50 (FL-110)", "6", "BX", "$18.40", "$110.40", item_code="FL-110")],
        totals={"subtotal": pv("$1,216.80", 1, "Merchandise: $1,216.80"), "tax_rate": pv("7.30%", 1),
                "tax_amount": pv("$88.83", 1), "total": pv("$1,305.63", 1, "Invoice Total: $1,305.63")}),
    "04_keswick_KES-88317.xlsx": lambda: doc_dict(
        identification={"title_as_printed": "INVOICE", "document_number": pv("KES-88317", 1, "KES-88317"),
                        "document_date": pv("12/05/2026", 1, "12/05/2026"), "terms": pv("Net 45", 1, "Net 45")},
        vendor={"name": pv("Keswick Electronics Supply LLC", 1), "tax_id": pv("00-5520913", 1),
                "bank_number_ending": "6032"},
        customer={"bill_to_name": pv(BILL_TO, 1), "references": [ref("purchase_order", "Customer PO", "PO-2026-0398")]},
        line_items=[line("Humidity sensor chip HS-220", "1000", None, "$4.25", "$4,250.00", item_code="HS-220")],
        totals={"subtotal": pv("$4,250.00", 1), "tax_amount": pv("$0.00", 1), "total": pv("$4,250.00", 1)}),
    "05_pellmont_PCS-1142.pdf": lambda: doc_dict(
        identification={"title_as_printed": "SERVICE INVOICE", "document_number": pv("PCS-1142", 1, "Invoice: PCS-1142"),
                        "document_date": pv("12/07/2026", 1, "Date: 12/07/2026"), "terms": pv("Net 30", 1)},
        vendor={"name": pv("Pellmont Calibration Services LLC", 1), "tax_id": pv("00-6278815", 1),
                "bank_number_ending": "6604"},
        customer={"bill_to_name": pv(BILL_TO, 1), "attention_or_requester": "Attn: Lena Ortiz, Engineering & R&D"},
        line_items=[line("On-site calibration, gas analyzers", "6", None, "$275.00", "$1,650.00", "service"),
                    line("Calibration certificates", "1", None, "$200.00", "$200.00", "service")],
        totals={"subtotal": pv("$1,850.00", 1), "amount_due": pv("$1,850.00", 1, "Amount Due: $1,850.00"),
                "total": pv("$1,850.00", 1, "Amount Due: $1,850.00")}),
    "06_ostrava_OLS-30552.docx": lambda: doc_dict(
        identification={"title_as_printed": "INVOICE", "document_number": pv("OLS-30552", 1, "Invoice No.  OLS-30552"),
                        "document_date": pv("12/09/2026", 1, "Invoice Date  12/09/2026"), "terms": pv("Net 30", 1)},
        vendor={"name": pv("Ostrava Lab Supply Co.", 1), "tax_id": pv("00-6631205", 1)},
        customer={"bill_to_name": pv(BILL_TO, 1), "attention_or_requester": "Attn: Lena Ortiz",
                  "cost_center_or_department": pv("CC-400", 1, "Cost Center: CC-400")},
        line_items=[line("Nitrile gloves, case of 1000", "4", None, "$62.00", "$248.00", item_code="NG-1000"),
                    line("Calibration gas, 100 ppm CO, 34 L cylinder", "3", None, "$118.50", "$365.50", item_code="CG-034"),
                    line("Borosilicate beakers, 250 ml, pack of 12", "5", None, "$27.80", "$139.00", item_code="BK-250")],
        totals={"subtotal": pv("$752.50", 1, "Subtotal  $752.50"), "tax_rate": pv("8.30%", 1),
                "tax_amount": pv("$62.46", 1), "total": pv("$814.96", 1, "TOTAL  $814.96")}),
}

FIXTURE_OUTPUTS = {
    "F01_credit_note_halvorsen.pdf": lambda: doc_dict(
        document_type="credit_note", document_type_evidence="CREDIT MEMO",
        identification={"title_as_printed": "CREDIT MEMO", "document_number": pv("HAL-CM-0318", 1, "Credit Memo No: HAL-CM-0318"),
                        "document_date": pv("12/11/2026", 1, "Date: 12/11/2026")},
        vendor={"name": pv("Halvorsen Precision Components, Inc.", 1)},
        customer={"bill_to_name": pv(BILL_TO, 1),
                  "references": [ref("original_invoice", "Original Invoice:", "HAL-24871"),
                                 ref("purchase_order", "Customer PO:", "PO-2026-0412")]},
        line_items=[line("Gasket kit GK-12 (returned)", "20", None, "$2.35", "($47.00)", "return", item_code="GK-12")],
        credit={"original_invoice_numbers": [pv("HAL-24871", 1)], "original_po_reference": pv("PO-2026-0412", 1),
                "credited_items": ["20 Gasket kit GK-12"], "credit_subtotal": pv("($47.00)", 1), "credited_tax": pv(),
                "total_credit": pv("($47.00)", 1, "Total Credit: ($47.00)"),
                "reason_text": "20 gasket kits returned, damaged in transit"}),
}


def mocked_outcome(setup, path, document: dict | None = None) -> DocumentOutcome:
    """An extraction outcome for ``path`` from a hand-written document, verified by the real code."""
    intake = intake_file(path, intake_limits(setup.loaded))
    document = document if document is not None else {**SAMPLE_OUTPUTS, **FIXTURE_OUTPUTS}[path.name]()
    outcome = DocumentOutcome(1, intake, "extracted", source="recorded", signals=scan_signals(intake))
    outcome.record = ExtractionRecord(
        extraction_id="mock-" + intake.sha256[:12], cache_key=hashlib.sha256(intake.sha256.encode()).hexdigest(),
        document_sha256=intake.sha256, source_filename=path.name, provider="openai", api="responses",
        model_requested="mock", model_reported=None, prompt_version=setup.prompt_version,
        prompt_sha256=setup.prompt_sha256, schema_version=1, schema_sha256=setup.schema_sha256, request_id=None,
        response_id=None, created_at=datetime(2026, 12, 12, tzinfo=timezone.utc), usage={}, latency_ms=None,
        cost_usd=None, text_layer_available=True, evidence_basis="text_layer",
        document=ExtractedDocument.model_validate(document))
    verify(outcome, setup)
    return outcome
