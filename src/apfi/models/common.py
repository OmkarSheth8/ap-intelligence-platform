"""Shared enums and constrained value types used across all layers.

Money fields use ``Money``: exact Decimals with at most two places. Floats are rejected at the model
boundary so binary rounding can never enter a ledger value. Identifiers are strings so leading zeros survive.
"""

from __future__ import annotations

from decimal import Decimal
from enum import StrEnum
from typing import Annotated

from pydantic import AfterValidator, BeforeValidator, StringConstraints

from apfi.money import MoneyError, require_cents, to_decimal


class DocumentType(StrEnum):
    """What a document is, as printed. Revised and reprinted invoices are invoices with
    revision/reprint indicators (``DocumentIdentification``)."""

    INVOICE = "invoice"
    CREDIT_NOTE = "credit_note"
    PAST_DUE_REMINDER = "past_due_reminder"      # a reminder about an earlier invoice, not a new bill
    STATEMENT = "statement"                      # an account statement listing several invoices
    QUOTE = "quote"
    SUPPORTING_DOCUMENT = "supporting_document"  # W-9, packing slip, letter, ...
    UNRECOGNIZED = "unrecognized"
    OTHER = "other"


BILL_TYPES = frozenset({DocumentType.INVOICE, DocumentType.CREDIT_NOTE})


class ConfidenceLevel(StrEnum):
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"


class ExtractionSource(StrEnum):
    """Whether processing used a fresh AI call or replayed a recorded extraction."""

    FRESH_AI = "fresh_ai"
    RECORDED = "recorded"        # shipped with the repository (data/extraction_cache), produced by a real model
    SESSION_CACHE = "session_cache"


class EvidenceBasis(StrEnum):
    TEXT_LAYER = "text_layer"
    NONE = "none"


def _money_input(value: object) -> Decimal:
    if isinstance(value, float):
        raise ValueError("float amounts are not accepted; use str, int or Decimal")
    try:
        return to_decimal(value)
    except MoneyError as exc:
        raise ValueError(str(exc)) from exc


def _cents(value: Decimal) -> Decimal:
    try:
        return require_cents(value)
    except MoneyError as exc:
        raise ValueError(str(exc)) from exc


Money = Annotated[Decimal, BeforeValidator(_money_input), AfterValidator(_cents)]
"""Exact amount with at most two decimal places; floats rejected."""

ExactDecimal = Annotated[Decimal, BeforeValidator(_money_input)]
"""Exact non-money decimal (rates, percentages); floats rejected."""

Sha256Hex = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
BankLast4 = Annotated[str, StringConstraints(pattern=r"^\d{4}$")]
NonEmptyStr = Annotated[str, StringConstraints(min_length=1)]
