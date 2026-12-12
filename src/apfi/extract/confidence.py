"""Evidence-based extraction confidence. The model's own opinion is never an input.

- **HIGH**: every critical field is verified on its cited page next to a
  matching label, and every applicable arithmetic check passes. The text layer
  is usable, and there is no hidden text, no embedded instruction and no
  disagreement with the deterministic signals. Facts are reliable enough for
  the rules engine, but HIGH still is NOT approval: the accounting rules
  decide.
- **MEDIUM**: the critical facts are verified, but something needs a glance:
  - a critical value has no recognizable label next to it (for the document
    date this is an ``[extraction]`` question, so the invoice is held: the bill
    date, posting period and due date depend on it);
  - a non-critical value is ambiguous or failed;
  - a key relationship could not be checked because inputs were not printed;
  - the text layer is only partial;
  - an evidence quote did not match;
  - the model noted an ambiguity;
  - an invoice's total was read only as its amount due, and the amount due is proven to be the invoice
    total (``amount_due_as_total``). This is a ``[review]`` note, so the invoice can still be
    posted. When it is not proven, the missing total keeps the extraction LOW, and the reason says why.
- **LOW**: a critical fact is missing, failed, printed as a different field, or
  unverifiable, or the arithmetic fails. LOW also applies when the document
  has no usable text layer, contains hidden text or embedded instructions,
  the model's output disagrees with the deterministic signals, or the type is
  unrecognized. For a Word or Excel file, a content warning (unaccepted tracked
  changes, external links, data connections, formula results never stored,
  formula errors, embedded objects) is LOW too. **LOW is never ready for
  financial entry**: it goes to human review.

Every reason is tagged with its source, so a correctly read but problematic
document is not mistaken for a failed extraction:
- ``[extraction]``: evidence that the extraction is wrong or unproven (failed
  or ambiguous grounding, wrong-field labels, missed signals, a value
  reported absent although its label is printed, arithmetic that fails
  because an input is not verified, a document date printed without a date
  label).
- ``[document]``: the document itself is the problem:
  - amounts verified as printed that do not reconcile;
  - hidden text, embedded instructions or no usable text layer;
  - a critical value that is genuinely not printed.
- ``[review]``: neutral items for a person (model notes, unlabeled values).

Critical fields depend on the document type. For bills (invoice, credit
note) they are the document number, document date, vendor name and the
governing total; for a credit note the governing total is the total credit.
For other documents only the vendor name is critical, because a statement or
supporting document may legitimately have no invoice number.
"""

from __future__ import annotations

from dataclasses import dataclass

from apfi.extract.arithmetic import ArithmeticCheck, ArithmeticReport
from apfi.extract.grounding import GroundingReport, parse_amount
from apfi.extract.intake import IntakeDocument
from apfi.extract.labels import TOTAL_FAMILIES, adjustments_printed, labelled_amounts, names_a_total, value_labels
from apfi.extract.signals import looks_like_instruction
from apfi.models.common import BILL_TYPES, DocumentType
from apfi.models.extraction import ExtractedDocument, FieldStatus, LineCategory
from apfi.text import masked_quote, shorten

DEDUCTION_CATEGORIES = (LineCategory.DISCOUNT, LineCategory.CREDIT, LineCategory.RETURN)


@dataclass(frozen=True)
class ExtractionConfidence:
    level: str                  # HIGH | MEDIUM | LOW
    reasons: tuple[str, ...]    # why it is not HIGH (empty for HIGH), each tagged [extraction]/[document]/[review]
    low_reasons: tuple[str, ...] = ()   # the reasons that made it LOW (a subset of ``reasons``)

    @property
    def ready_for_rules(self) -> bool:
        """Only HIGH/MEDIUM facts may feed the rules engine; LOW goes to human review."""
        return self.level != "LOW"

    def by_source(self, source: str) -> list[str]:
        return [r for r in self.reasons if r.startswith(f"[{source}]")]


def _printed_inconsistency(check: ArithmeticCheck, grounding: GroundingReport) -> bool:
    """True when every input of a failed check is verified as printed (and not a wrong-field label)."""
    if not check.fields:
        return False
    for name in check.fields:
        g = grounding.get(name)
        if g is None or g.status != "verified" or g.association == "conflict":
            return False
    return True


@dataclass(frozen=True)
class AmountDueAsTotal:
    established: bool
    explanation: str            # why the amount due is the invoice total, or why it cannot stand in for it


def amount_due_as_total(intake: IntakeDocument, doc: ExtractedDocument, grounding: GroundingReport,
                        arithmetic: ArithmeticReport) -> AmountDueAsTotal | None:
    """May an invoice's amount due establish its total when the total was reported absent?

    A model may read "TOTAL DUE $16,948.80" into the amount due and leave the total empty.
    The amount due stands in for the total only when every one of these holds, in this order:
    1. it is verified on its cited page, next to a label of the total family, with its evidence quote there;
    2. a label printed with it says "total" ("TOTAL DUE", "Invoice Total"); "Amount Due" or "Balance Due"
       alone names what is owed, not what the invoice totals;
    3. the printed subtotal, tax, freight and other charges, each verified as printed, add up to it exactly;
    4. no deduction is reported: no negative charge, and no discount, credit or return line;
    5. no payment, deposit, credit, discount, retainage or other adjustment is printed anywhere (``ADJUSTMENTS``);
    6. no other amount printed under a total label differs from it.
    Every other verification and every accounting rule still applies. Returns None when the question does not
    arise: the document is not an invoice, or a total was reported (it then governs, as before).
    """
    totals = doc.totals
    if (doc.document_type != DocumentType.INVOICE or doc.credit is not None
            or totals.total.status != FieldStatus.ABSENT):
        return None

    def no(reason: str) -> AmountDueAsTotal:
        return AmountDueAsTotal(False, reason)

    due = grounding.get("totals.amount_due")
    if due is None or due.status == "missing":
        return no("no amount due is reported either")
    if due.status != "verified" or due.association != "confirmed" or due.evidence_found is False:
        detail = due.note or ("its evidence quote is not on the page" if due.association == "confirmed"
                              else "no total label next to it")
        return no(f"the amount due {due.value} is not verified on its page next to a total label "
                  f"({due.status}: {detail})")
    amount = parse_amount(due.value)
    if amount is None or amount <= 0:
        return no(f"the amount due {due.value} is not a positive amount")
    labels = value_labels(intake, due.cited_page, due.value)
    named = [label for label in labels if names_a_total(label)]
    if not named:
        shown = ", ".join(repr(label) for label in dict.fromkeys(labels) if label) or "no label"
        return no(f"its printed label ({shown}) does not name a total")
    check = arithmetic.amount_due_reconciliation
    if check is None or check.status != "pass":
        if check is not None and check.status == "fail":
            return no(f"the printed subtotal, tax and charges do not add up to it (they give {check.derived}; "
                      f"the amount due is {check.printed})")
        return no("the printed subtotal, tax and charges cannot be added up: "
                  + (check.note if check is not None else "not checked"))
    unverified = [name for name in check.fields if name != "totals.amount_due"
                  and ((g := grounding.get(name)) is None or g.status != "verified"
                       or g.association in ("conflict", "unlabeled"))]
    if unverified:
        return no(f"not every amount in that sum is verified as printed ({', '.join(unverified)})")
    deductions = [f"{c.label!r} {c.amount.value}" for c in totals.other_charges
                  if (value := parse_amount(c.amount.value)) is not None and value < 0]
    deductions += [f"line {item.description[:40]!r} ({item.category.value})" for item in doc.line_items
                   if item.category in DEDUCTION_CATEGORIES
                   or ((value := parse_amount(item.amount)) is not None and value < 0)]
    if deductions:
        return no(f"a deduction is reported: {deductions[0]}")
    adjustments = adjustments_printed(intake)
    if adjustments:
        page, wording = adjustments[0]
        return no(f"an adjustment is printed: {wording!r} on page {page}")
    others = [(page, label, printed) for page, label, printed in labelled_amounts(intake, TOTAL_FAMILIES)
              if (value := parse_amount(printed)) is None or abs(value) != amount]
    if others:
        page, label, printed = others[0]
        return no(f"another total is printed: {label!r} {printed} on page {page}")
    terms = [f"subtotal {parse_amount(totals.subtotal.value)}"]
    terms += [f"{name} {parse_amount(pv.value)}" for name, pv in (("tax", totals.tax_amount),
                                                                    ("freight", totals.freight_or_delivery))
              if pv.value]
    terms += [f"{c.label} {parse_amount(c.amount.value)}" for c in totals.other_charges]
    return AmountDueAsTotal(True, f"totals.total was reported absent; the amount due {amount} is the invoice total: "
                                  f"it is printed on page {due.cited_page} as {named[0]!r}, "
                                  f"{' + '.join(terms)} = {check.derived} exactly"
                                  + (f" ({check.note})" if check.note else "")
                                  + ", and no deduction, payment, credit, deposit, discount or other "
                                    "total is printed")


def assess(intake: IntakeDocument, doc: ExtractedDocument, grounding: GroundingReport,
           arithmetic: ArithmeticReport) -> ExtractionConfidence:
    low: list[str] = []
    medium: list[str] = []
    is_bill = doc.document_type in BILL_TYPES

    if doc.document_type == DocumentType.UNRECOGNIZED:
        low.append("[review] the model could not recognize the document type")
    if intake.text_layer == "none":
        low.append("[document] no usable text layer: values cannot be verified (scanned or image-only PDF)"
                   if intake.source_format == "pdf" else
                   "[document] no usable text layer: the file holds no readable text (only images or objects)")
    elif intake.text_layer == "partial":
        medium.append("[document] some pages have no usable text layer")
    if intake.hidden_text:
        low.append(f"[document] {len(intake.hidden_text)} hidden or invisible text fragment(s) found")
    for warning in intake.content_warnings:            # Word and Excel only (apfi.extract.office)
        low.append(f"[document] {warning}")
    if doc.embedded_instructions:
        # The model's classification alone does not decide this, just as its self-reported
        # confidence does not. An instruction is treated as an injection attempt when the
        # deterministic scanner recognizes it, or when the reported text itself matches a known
        # pattern. Anything else (a disclaimer, an ordinary vendor note the model was cautious
        # about) is quoted for a person instead.
        corroborated = [t for t in doc.embedded_instructions if looks_like_instruction(t)]
        if corroborated or "embedded_instruction" in grounding.signal_kinds:
            low.append("[document] the document contains instructions addressed to the AP process or an AI: "
                       + "; ".join(f'"{shorten(t, 120)}"' for t in (corroborated or doc.embedded_instructions)))
        else:
            medium.append("[review] the model reported text as an instruction, but no injection pattern matches it: "
                          + "; ".join(f'"{shorten(t, 120)}"' for t in doc.embedded_instructions))
    for finding in grounding.signal_findings:
        low.append(f"[extraction] deterministic check disagrees: {finding}")

    # A payment-instruction change is never dismissed because the deterministic scanner missed it.
    # Corroboration is required before DOWNGRADING an instruction, never before surfacing a payment
    # change: the request stays in the record for the payment-details control (CTL-05) and, when only
    # the model saw it, a review note says so explicitly.
    if doc.vendor.payment_change_requests and "payment_change" not in grounding.signal_kinds:
        medium.append("[review] a payment-instruction change was reported by the model but matched no "
                      "deterministic pattern; it is still treated as a payment change and needs verification: "
                      + "; ".join(f'"{masked_quote(r.text, 100)}"' for r in doc.vendor.payment_change_requests))

    governing = amount_due_as_total(intake, doc, grounding, arithmetic)
    for check in grounding.checks:
        critical = check.critical and (is_bill or check.field == "vendor.name"
                                       or check.field.startswith("vendor.payment_change_requests"))
        label = f"{check.field} {check.status}" + (f" ({check.note})" if check.note else "")
        if critical and check.status == "missing":
            source = "extraction" if check.note.startswith("reported absent, but") else "document"
            if check.field == "totals.total" and governing is not None:
                if governing.established:
                    # The governing total is proven, but from another field than the one read: a glance, not a
                    # hold. HIGH keeps its meaning: every critical field read and verified as itself.
                    medium.append(f"[review] {governing.explanation}")
                    continue
                label += f"; the amount due cannot stand in for it: {governing.explanation}"
            low.append(f"[{source}] {label}")
        elif critical and check.status in ("failed", "unverifiable"):
            low.append(f"[extraction] {label}")
        elif critical and check.status == "ambiguous":
            medium.append(f"[extraction] {label}")
        elif check.status in ("failed", "ambiguous"):
            medium.append(f"[extraction] {label}")
        elif critical and check.status == "verified" and check.association == "unlabeled":
            if check.field == "identification.document_date":
                # The invoice date sets the posting period and the due date. Printed without a date label,
                # it may be another date on the page, such as a service period inside a line description,
                # so which date is the invoice date is unproven: a person confirms it.
                medium.append(f"[extraction] {check.field}: {check.value} is printed on page {check.cited_page} "
                              "without a date label, so it may be another date on the document (such as a service "
                              "or line date); the invoice date, posting period and due date depend on it")
            else:
                medium.append(f"[review] {check.field}: printed on page {check.cited_page} without a recognized label")
        elif critical and check.status == "verified" and check.evidence_found is False:
            medium.append(f"[review] {check.field}: evidence quote not found on page {check.cited_page}")

    for check in arithmetic.checks:
        if check.status == "fail":
            detail = (f"{check.name} (printed {check.printed}, derived {check.derived}"
                      + (f"; {check.note}" if check.note else "") + ")")
            if _printed_inconsistency(check, grounding):
                low.append(f"[document] printed amounts do not reconcile: {detail}")
            else:
                low.append(f"[extraction] arithmetic fails and an input is not verified as printed: {detail}")
        elif check.status == "insufficient_data" and is_bill and "total" in check.name:
            medium.append(f"[review] arithmetic not checkable: {check.name}")
    if doc.extraction_notes:
        medium.append(f"[review] {len(doc.extraction_notes)} extraction note(s) from the model")

    if low:
        return ExtractionConfidence("LOW", tuple(low + medium), tuple(low))
    if medium:
        return ExtractionConfidence("MEDIUM", tuple(medium))
    return ExtractionConfidence("HIGH", ())
