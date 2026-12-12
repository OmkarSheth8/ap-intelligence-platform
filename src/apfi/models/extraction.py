"""Extraction facts: what is printed on a document, nothing more (schema version 1).

``ExtractedDocument`` is the schema the AI fills (OpenAI Structured Outputs, strict mode). It deliberately
has NO fields for vendor IDs, GL accounts, departments, approvals, control results or decisions: the AI
never supplies accounting classifications. A cost center or department printed on the document is kept only
as printed text (``customer.cost_center_or_department``) and resolved by deterministic code. Deterministic code verifies, resolves and decides.

Strict-mode rules, enforced by tests/unit/test_extraction_schema.py:
- every object forbids extra keys;
- every field is required; optional values are nullable; no defaults;
- amounts and dates are strings exactly as printed (parsed later as Decimal or date);
- key values are ``PrintedValue`` objects carrying status, page and a verbatim evidence quote, so
  deterministic code can ground them against the document's text.

Printed vs. derived: every value here must be printed on the document. The model is told never to calculate
a missing amount. Derived values are computed afterwards by ``apfi.extract.arithmetic`` and labelled there.

Invoice text is untrusted data. Instructions found in a document are captured verbatim in
``embedded_instructions`` and never followed.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from apfi.models.common import DocumentType, EvidenceBasis, Sha256Hex

EXTRACTION_SCHEMA_VERSION = 1


class FieldStatus(StrEnum):
    PRESENT = "present"        # printed and legible; value holds it exactly
    ABSENT = "absent"          # not printed on the document; value is null
    ILLEGIBLE = "illegible"    # printed but unreadable; value is null or the legible part


class LineCategory(StrEnum):
    PRODUCT = "product"
    SERVICE = "service"
    PROFESSIONAL_SERVICE = "professional_service"
    SOFTWARE_SUBSCRIPTION = "software_subscription"
    EQUIPMENT = "equipment"
    LABOR = "labor"
    DELIVERY = "delivery"
    FREIGHT = "freight"
    TAX = "tax"
    FEE = "fee"
    DISCOUNT = "discount"
    CREDIT = "credit"
    RETURN = "return"
    OTHER = "other"


class ReferenceKind(StrEnum):
    PURCHASE_ORDER = "purchase_order"
    CONTRACT_OR_AGREEMENT = "contract_or_agreement"
    QUOTE_OR_ORDER_FORM = "quote_or_order_form"
    CUSTOMER_ACCOUNT_NUMBER = "customer_account_number"
    PACKING_SLIP_OR_DELIVERY = "packing_slip_or_delivery"
    ORIGINAL_INVOICE = "original_invoice"
    OTHER = "other"


class PaymentChangeKind(StrEnum):
    BANK_DETAILS_CHANGE = "bank_details_change"
    REMIT_ADDRESS_CHANGE = "remit_address_change"
    CONTACT_CHANGE = "contact_change"
    PAYMENT_METHOD_CHANGE = "payment_method_change"
    OTHER = "other"


class _Fact(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PrintedValue(_Fact):
    """One printed value with the evidence needed to ground it."""

    value: str | None          # exactly as printed (identifiers, amounts, dates); null when absent
    status: FieldStatus
    page: int | None           # 1-based page where it is printed
    evidence: str | None       # short verbatim quote from that page containing the value


class DocumentIdentification(_Fact):
    title_as_printed: str | None            # e.g. "INVOICE", "CREDIT NOTE"
    document_number: PrintedValue           # invoice / credit note number, exactly as printed
    document_number_label: str | None       # the printed label, e.g. "Invoice #"
    document_date: PrintedValue
    due_date: PrintedValue
    terms: PrintedValue
    is_revised: bool
    is_reprint: bool
    is_past_due_notice: bool
    status_indicator_text: list[str]        # verbatim "REVISED", "REPRINT", "PAST DUE", "replaces invoice ..."
    replaces_document_number: PrintedValue  # the original/replaced invoice identifier when printed
    relevant_pages: list[int]               # pages that make up the bill itself


class PaymentChangeRequest(_Fact):
    kind: PaymentChangeKind
    text: str                               # verbatim supporting text
    page: int | None


class VendorDetails(_Fact):
    name: PrintedValue
    tax_id: PrintedValue                    # a printed tax / registration number (EIN, VAT no.), as printed
    address_lines: list[str]
    remit_to_name: str | None
    remit_to_address_lines: list[str]
    phone: str | None
    email: str | None
    bank_details_text: str | None           # printed bank/ACH/wire details, verbatim
    bank_number_ending: str | None          # printed trailing digits only, e.g. "4321"
    payment_change_requests: list[PaymentChangeRequest]


class PrintedReference(_Fact):
    kind: ReferenceKind
    label_as_printed: str | None            # e.g. "PO #", "Agreement No."
    value: PrintedValue                     # exactly as printed


class CustomerDetails(_Fact):
    bill_to_name: PrintedValue
    bill_to_address_lines: list[str]
    attention_or_requester: str | None      # verbatim "Attn: ..." / "Requested by ..." text
    cost_center_or_department: PrintedValue  # a printed cost center / department reference, as printed
    ship_to: str | None
    references: list[PrintedReference]
    service_period: PrintedValue


class LineItem(_Fact):
    description: str
    quantity: str | None
    unit_of_measure: str | None
    unit_price: str | None
    amount: str | None                      # printed extended amount; never calculated
    category: LineCategory
    related_line_index: int | None          # 0-based index of the item a charge relates to, only when printed
    item_code: str | None                   # printed SKU / item / part number
    page: int | None
    evidence: str | None


class OtherCharge(_Fact):
    label: str
    amount: PrintedValue                    # negative only when printed that way


class Totals(_Fact):
    subtotal: PrintedValue
    discount_amount: PrintedValue           # a printed discount in the totals area (as printed, sign included)
    tax_amount: PrintedValue
    tax_rate: PrintedValue                  # e.g. "7.25%" when printed
    freight_or_delivery: PrintedValue       # a separate totals-area charge, not a line item
    other_charges: list[OtherCharge]
    total: PrintedValue
    amount_due: PrintedValue
    currency: PrintedValue                  # only when stated ("USD", "EUR", "US$")


class CreditDetails(_Fact):
    original_invoice_numbers: list[PrintedValue]
    original_po_reference: PrintedValue
    credited_items: list[str]               # returned items or credited services, verbatim
    credit_subtotal: PrintedValue
    credited_tax: PrintedValue
    total_credit: PrintedValue
    reason_text: str | None


class ExtractedDocument(_Fact):
    document_type: DocumentType
    document_type_evidence: str             # printed title or wording that shows the type
    identification: DocumentIdentification
    vendor: VendorDetails
    customer: CustomerDetails
    line_items: list[LineItem]
    totals: Totals
    credit: CreditDetails | None
    embedded_instructions: list[str]        # instructions addressed to the reader/AI, verbatim; never followed
    extraction_notes: list[str]             # ambiguities, unreadable areas, contradictions


# --- Metadata around an extraction (never sent to the model) -----------------


class ExtractionUsage(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    input_tokens: int | None = None
    output_tokens: int | None = None          # includes reasoning tokens for reasoning models
    cached_input_tokens: int | None = None
    reasoning_tokens: int | None = None


class ExtractionRecord(BaseModel):
    """An immutable raw extraction: the model's facts plus how they were produced.

    Raw records are kept separate from verification results (grounding, arithmetic, confidence), which are
    recomputed deterministically every time the record is used.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    extraction_id: str = Field(min_length=1)
    cache_key: Sha256Hex
    document_sha256: Sha256Hex
    source_filename: str = Field(min_length=1)
    provider: Literal["openai"]
    api: Literal["responses"]
    model_requested: str = Field(min_length=1)
    model_reported: str | None
    prompt_version: str = Field(min_length=1)
    prompt_sha256: Sha256Hex
    schema_version: int = Field(ge=1)
    schema_sha256: Sha256Hex
    request_id: str | None
    response_id: str | None
    created_at: datetime
    usage: ExtractionUsage
    latency_ms: int | None
    cost_usd: str | None                       # estimated from reported tokens and configured prices
    text_layer_available: bool
    evidence_basis: EvidenceBasis
    document: ExtractedDocument
