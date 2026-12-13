"""Normalization: the printed strings of an extraction become typed facts, once.

Amounts become Decimals, dates become dates, identifiers are normalized, the currency is recognized and a
credit note's total becomes negative. Nothing is inferred: a value that cannot be read exactly stays None and
the reason is recorded in ``problems``. The controls work only from these facts.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation

from apfi.dates import parse_service_period, terms_days, try_date
from apfi.models.common import DocumentType
from apfi.models.extraction import ExtractedDocument, FieldStatus, PrintedValue, ReferenceKind
from apfi.money import MoneyError, parse_money_text
from apfi.text import core_number, normalize_document_number

_CURRENCY_CODES = {"USD": "USD", "US$": "USD", "EUR": "EUR", "€": "EUR", "GBP": "GBP", "£": "GBP", "CAD": "CAD",
                   "C$": "CAD", "AUD": "AUD", "JPY": "JPY", "¥": "JPY", "CHF": "CHF", "MXN": "MXN"}
_CURRENCY_WORDS = {"us dollars": "USD", "u.s. dollars": "USD", "dollars": "USD", "euro": "EUR", "euros": "EUR",
                   "pounds sterling": "GBP", "canadian dollars": "CAD"}
_CODE_PREFIX = re.compile(r"^\s*(US\$|C\$|[A-Z]{3}|[€£¥])\s*")
_CODE_SUFFIX = re.compile(r"\s*([A-Z]{3})\s*$")
_QUANTITY = re.compile(r"^\s*-?\d{1,3}(?:,\d{3})*(?:\.\d+)?\s*$|^\s*-?\d+(?:\.\d+)?\s*$")
_RATE = re.compile(r"(-?\d+(?:\.\d+)?)\s*%?")


def parse_amount(text: str | None) -> tuple[Decimal | None, str | None]:
    """A printed amount and any currency printed with it: "$1,234.56" -> (1234.56, None);
    "EUR 2,900.00" -> (2900.00, "EUR"); "(47.00)" -> (-47.00, None)."""
    if text is None or not str(text).strip():
        return None, None
    raw = str(text).strip()
    currency = None
    if m := _CODE_PREFIX.match(raw):
        code = m.group(1)
        if code in _CURRENCY_CODES:
            currency = _CURRENCY_CODES[code]
            raw = raw[m.end():]
    elif (m := _CODE_SUFFIX.search(raw)) and m.group(1) in _CURRENCY_CODES:
        currency = _CURRENCY_CODES[m.group(1)]
        raw = raw[:m.start()]
    try:
        return parse_money_text(raw), currency
    except MoneyError:
        return None, currency


def parse_quantity(text: str | None) -> Decimal | None:
    if text is None or not _QUANTITY.match(str(text)):
        return None
    try:
        return Decimal(str(text).replace(",", "").strip())
    except InvalidOperation:
        return None


def parse_unit_price(text: str | None) -> Decimal | None:
    """Unit prices may carry more than two decimals ("$0.0425"); parsed exactly."""
    value, _ = parse_amount(text)
    return value


def parse_rate(text: str | None) -> Decimal | None:
    """A printed tax rate as a fraction: "7.30%" -> 0.0730, "0.073" -> 0.073."""
    if not text:
        return None
    m = _RATE.search(str(text))
    if not m:
        return None
    value = Decimal(m.group(1))
    if value < 0:
        return None
    return value / 100 if ("%" in str(text) or value > 1) else value


def currency_of(text: str | None) -> str | None:
    if not text:
        return None
    t = text.strip()
    if t.upper() in _CURRENCY_CODES:
        return _CURRENCY_CODES[t.upper()]
    return _CURRENCY_WORDS.get(t.lower())


@dataclass
class LineFacts:
    index: int
    description: str
    item_code: str | None
    quantity: Decimal | None
    unit_price: Decimal | None
    amount: Decimal | None
    category: str
    page: int | None


@dataclass
class InvoiceFacts:
    doc_type: str
    is_bill: bool
    vendor_name: str | None
    vendor_tax_id: str | None
    bill_to_name: str | None
    remit_lines: list[str]
    bank_last4: str | None
    payment_change_texts: list[str]
    invoice_number: str | None
    normalized_number: str | None
    core_number: str | None
    invoice_date: date | None
    due_date: date | None
    terms_text: str | None
    terms_days: int | None
    po_numbers: list[str]
    contract_refs: list[str]
    original_invoice_refs: list[str]
    other_refs: list[tuple[str, str]]
    cost_center: str | None
    attention: str | None
    service_period: tuple[date, date] | None
    subtotal: Decimal | None
    discount: Decimal | None
    tax: Decimal | None
    tax_rate: Decimal | None
    tax_rate_text: str | None
    freight: Decimal | None
    other_charges: Decimal | None
    total: Decimal | None
    amount_due: Decimal | None
    currency: str | None                 # stated currency, or one printed with an amount
    lines: list[LineFacts]
    embedded_instructions: list[str]
    flags: list[str]                     # revised, reprint, past due
    problems: list[str] = field(default_factory=list)

    @property
    def payment_change_requested(self) -> bool:
        return bool(self.payment_change_texts)

    @property
    def effective_currency(self) -> str:
        return self.currency or "USD"


def _value(pv: PrintedValue | None) -> str | None:
    if pv is None or pv.status != FieldStatus.PRESENT or pv.value is None or not pv.value.strip():
        return None
    return pv.value.strip()


#: A reference field printed as absent ("Purchase order: Not applicable") is no reference at all, not a reference
#: whose value is those words. Compared without case, spacing or punctuation.
_ABSENT = {"na", "none", "notapplicable", "notavailable", "notprovided", "notrequired", "nil", "null", "nopo",
           "tbd", "pending", "unknown"}


def printed_as_absent(text: str) -> bool:
    key = "".join(ch for ch in text.lower() if ch.isalnum())
    return not key or key in _ABSENT


def _unique(values: list[str]) -> list[str]:
    """The same reference printed twice (or reported in two places) counts once, compared without spacing."""
    seen, out = set(), []
    for value in values:
        key = "".join(value.split()).upper()
        if key not in seen:
            seen.add(key)
            out.append(value)
    return out


def build_facts(doc: ExtractedDocument) -> InvoiceFacts:
    problems: list[str] = []
    currencies: set[str] = set()

    def amount(pv: PrintedValue | None, name: str) -> Decimal | None:
        text = _value(pv)
        if text is None:
            return None
        value, cur = parse_amount(text)
        if cur:
            currencies.add(cur)
        if value is None:
            problems.append(f"{name}: printed amount {text!r} could not be read")
        return value

    def a_date(pv: PrintedValue | None, name: str) -> date | None:
        text = _value(pv)
        if text is None:
            return None
        value = try_date(text)
        if value is None:
            problems.append(f"{name}: printed date {text!r} could not be read")
        return value

    ident, vendor, customer, totals = doc.identification, doc.vendor, doc.customer, doc.totals
    number = _value(ident.document_number)
    normalized = core = None
    if number:
        try:
            normalized = normalize_document_number(number)
            core = core_number(normalized)
        except ValueError:
            problems.append(f"document number {number!r} has no letters or digits")

    refs = {kind: [] for kind in ReferenceKind}
    for ref in customer.references:
        text = _value(ref.value)
        if text and not printed_as_absent(text):
            refs[ref.kind].append(text)
    original_refs = list(refs[ReferenceKind.ORIGINAL_INVOICE])
    if doc.credit:
        original_refs += [v for v in (_value(pv) for pv in doc.credit.original_invoice_numbers) if v]
        po_ref = _value(doc.credit.original_po_reference)
        if po_ref and not printed_as_absent(po_ref):
            refs[ReferenceKind.PURCHASE_ORDER].append(po_ref)

    lines = []
    for i, li in enumerate(doc.line_items):
        value, cur = parse_amount(li.amount)
        if cur:
            currencies.add(cur)
        if li.amount and value is None:
            problems.append(f"line {i + 1}: printed amount {li.amount!r} could not be read")
        price, cur = parse_amount(li.unit_price)
        if cur:
            currencies.add(cur)
        lines.append(LineFacts(i, li.description, (li.item_code or "").strip() or None, parse_quantity(li.quantity),
                               price, value, li.category.value, li.page))

    total = amount(totals.total, "total")
    amount_due = amount(totals.amount_due, "amount due")
    is_credit = doc.document_type == DocumentType.CREDIT_NOTE
    if is_credit and doc.credit:
        credit_total = amount(doc.credit.total_credit, "total credit")
        total = credit_total if credit_total is not None else total
        if total is not None:
            total = -abs(total)
    stated = currency_of(_value(totals.currency))
    if stated:
        currencies.add(stated)
    if len(currencies) > 1:
        problems.append(f"more than one currency printed: {', '.join(sorted(currencies))}")
    currency = stated or (sorted(currencies)[0] if currencies else None)

    terms_text = _value(ident.terms)
    service = parse_service_period(_value(customer.service_period))
    if _value(customer.service_period) and service is None:
        problems.append(f"service period {_value(customer.service_period)!r} could not be read exactly")
    flags = [name for name, on in (("revised", ident.is_revised), ("reprint", ident.is_reprint),
                                   ("past_due_notice", ident.is_past_due_notice)) if on]
    return InvoiceFacts(
        doc_type=doc.document_type.value,
        is_bill=doc.document_type in (DocumentType.INVOICE, DocumentType.CREDIT_NOTE),
        vendor_name=_value(vendor.name), vendor_tax_id=_value(vendor.tax_id),
        bill_to_name=_value(customer.bill_to_name),
        remit_lines=list(vendor.remit_to_address_lines), bank_last4=(vendor.bank_number_ending or "").strip() or None,
        payment_change_texts=[r.text for r in vendor.payment_change_requests],
        invoice_number=number, normalized_number=normalized, core_number=core,
        invoice_date=a_date(ident.document_date, "invoice date"), due_date=a_date(ident.due_date, "due date"),
        terms_text=terms_text, terms_days=terms_days(terms_text),
        po_numbers=_unique(refs[ReferenceKind.PURCHASE_ORDER]),
        contract_refs=_unique(refs[ReferenceKind.CONTRACT_OR_AGREEMENT]),
        original_invoice_refs=_unique(original_refs),
        other_refs=[(k.value, v) for k in (ReferenceKind.QUOTE_OR_ORDER_FORM, ReferenceKind.CUSTOMER_ACCOUNT_NUMBER,
                                           ReferenceKind.PACKING_SLIP_OR_DELIVERY, ReferenceKind.OTHER)
                    for v in refs[k]],
        cost_center=_value(customer.cost_center_or_department), attention=customer.attention_or_requester,
        service_period=service,
        subtotal=amount(totals.subtotal, "subtotal"), discount=amount(totals.discount_amount, "discount"),
        tax=amount(totals.tax_amount, "tax"), tax_rate=parse_rate(_value(totals.tax_rate)),
        tax_rate_text=_value(totals.tax_rate), freight=amount(totals.freight_or_delivery, "freight"),
        other_charges=sum((v for v in (amount(c.amount, f"charge {c.label}") for c in totals.other_charges)
                           if v is not None), Decimal("0")) if totals.other_charges else None,
        total=total if total is not None else (amount_due if not is_credit else None), amount_due=amount_due,
        currency=currency, lines=lines, embedded_instructions=list(doc.embedded_instructions), flags=flags,
        problems=problems)
