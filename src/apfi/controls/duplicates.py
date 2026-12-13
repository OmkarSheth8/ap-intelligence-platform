"""Duplicate detection (CTL-06, POL-AP 8): transaction identity, never file names.

Tiers, within one vendor and one document type (an invoice is never a duplicate of a credit note):

0. The identical file (same SHA-256) was already submitted: a duplicate whatever was read from it.
1. The same document number after normalization (case, spaces, punctuation ignored): a duplicate.
2. The same core number (prefix and padding aside) with at least ``core_number_min_signals`` agreeing
   signals (invoice date, total): a duplicate. A shared core number alone is never enough.
3. The same total and invoice date under a different number: a *possible* duplicate, reviewed by the AP
   Manager (POL-AP 8.2); it does not block on its own.

A match against an invoice that was later reversed is reviewed rather than rejected: the vendor may be
legitimately re-billing a cancelled invoice.
"""

from __future__ import annotations

from dataclasses import dataclass

from apfi.reference.lookups import PriorInvoice, Reference
from apfi.text import unpadded
from apfi.workflow.facts import InvoiceFacts


@dataclass(frozen=True)
class DuplicateFinding:
    outcome: str                     # duplicate | possible | none | not_checked
    tier: str
    matches: tuple[str, ...]
    explanation: str
    evidence: dict


def _describe(p: PriorInvoice) -> str:
    when = p.invoice_date.isoformat() if p.invoice_date else "no date"
    total = f"{p.total:,.2f}" if p.total is not None else "no total"
    source = "history" if p.origin == "history" else "this session"
    return f"{p.doc_id} ({source}, {p.invoice_number!r}, {when}, {total}, {p.status})"


def check_duplicates(ref: Reference, facts: InvoiceFacts, *, vendor_id: str | None, doc_id: str,
                     sha256: str | None, min_signals: int) -> DuplicateFinding:
    same_file = ref.same_file(sha256, exclude_doc=doc_id)
    if same_file:
        return DuplicateFinding("duplicate", "0 identical file", tuple(same_file),
                                f"This exact file was already submitted as {', '.join(same_file)}.",
                                {"expected": "a file not submitted before", "actual": f"same SHA-256 as "
                                 f"{', '.join(same_file)}", "source": "document fingerprint"})
    if not vendor_id and facts.normalized_number:
        # The vendor is not in the master yet: the same number under the same printed vendor name is still a
        # likely duplicate. Only "possible", since neither vendor identity is verified; it becomes a confirmed
        # finding once the vendor is identified and the invoice is validated again.
        same = [p for p in ref.unidentified_invoices(facts.vendor_name, exclude_doc=doc_id)
                if p.doc_type == facts.doc_type and p.normalized_number == facts.normalized_number]
        if same:
            listed = "; ".join(_describe(p) for p in same)
            return DuplicateFinding("possible", "1 same number, vendor not yet identified",
                                    tuple(p.doc_id for p in same),
                                    f"Invoice {facts.invoice_number} from {facts.vendor_name} was already submitted: "
                                    f"{listed}. The vendor is not identified yet, so this is a likely duplicate to "
                                    "confirm.",
                                    {"expected": "no earlier submission of this invoice", "actual": listed,
                                     "source": "invoice register (printed vendor name)"})
    if not (vendor_id and facts.normalized_number):
        return DuplicateFinding("not_checked", "", (), "The vendor or the invoice number is not established, so "
                                "the invoice cannot be compared with what was already submitted; it is checked "
                                "again once they are.", {})

    prior = [p for p in ref.prior_invoices(vendor_id, exclude_doc=doc_id) if p.doc_type == facts.doc_type]
    checked = {"compared_with": len(prior), "vendor_id": vendor_id, "normalized_number": facts.normalized_number}

    def found(tier: str, matches: list[PriorInvoice], why: str) -> DuplicateFinding:
        reversed_only = all(p.status == "reversed" for p in matches)
        outcome = "possible" if reversed_only else "duplicate"
        note = (" The earlier invoice was reversed, so this may be a legitimate re-bill: the AP Manager decides."
                if reversed_only else "")
        return DuplicateFinding(outcome, tier, tuple(p.doc_id for p in matches),
                                f"{why}: {'; '.join(_describe(p) for p in matches)}.{note}",
                                {"expected": "no earlier submission of this invoice",
                                 "actual": "; ".join(_describe(p) for p in matches), "source": "invoice register",
                                 "tier": tier, **checked})

    exact = [p for p in prior if p.normalized_number == facts.normalized_number]
    if exact:
        return found("1 same number", exact, f"Invoice {facts.invoice_number} was already submitted by this vendor")

    key = unpadded(facts.core_number)
    if key:
        same_core = [p for p in prior if p.core_number and unpadded(p.core_number) == key]
        corroborated = []
        for p in same_core:
            signals = [name for name, agrees in (("invoice date", facts.invoice_date and p.invoice_date == facts.invoice_date),
                                                 ("total", facts.total is not None and p.total == facts.total))
                       if agrees]
            if len(signals) >= min_signals:
                corroborated.append((p, signals))
        if corroborated:
            p, signals = corroborated[0]
            finding = found("2 same core number", [p],
                            f"Invoice {facts.invoice_number} has the same core number {key} as an earlier invoice "
                            f"from this vendor, with the same {' and '.join(signals)}")
            return finding
        if same_core:
            checked["same_core_without_agreement"] = [p.doc_id for p in same_core]

    if facts.total is not None and facts.invoice_date:
        same_amount_date = [p for p in prior if p.total == facts.total and p.invoice_date == facts.invoice_date]
        if same_amount_date:
            return DuplicateFinding("possible", "3 same total and date", tuple(p.doc_id for p in same_amount_date),
                                    f"An invoice with the same total and date but a different number was already "
                                    f"submitted: {'; '.join(_describe(p) for p in same_amount_date)}. The AP Manager "
                                    "confirms whether it is the same bill.",
                                    {"expected": "no earlier invoice with the same total and date",
                                     "actual": "; ".join(_describe(p) for p in same_amount_date),
                                     "source": "invoice register", **checked})
    note = ""
    if checked.get("same_core_without_agreement"):
        note = (f" It shares its core number with {', '.join(checked['same_core_without_agreement'])}, but neither "
                "the date nor the total agrees, and a shared core number alone is not a duplicate.")
    return DuplicateFinding("none", "", (), f"No earlier submission matches invoice {facts.invoice_number} for this "
                            f"vendor ({len(prior)} compared).{note}", checked)
