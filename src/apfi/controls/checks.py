"""The analysis of one document against the records, and the control checks that judge it.

``analyze`` resolves what the document refers to (vendor, PO and lines, contract, department, period,
original invoice) without judging. ``run_controls`` applies CTL-01..CTL-19 to that analysis and the coding
proposal. Everything here is deterministic and reads only through ``Reference``.

A control whose subject is decided by another control's failure (for example coding while the vendor is
unknown) answers ``not_applicable`` and says which control decides first, so one root cause is reported once.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from apfi.controls.catalog import ControlResult, result
from apfi.controls.duplicates import DuplicateFinding, check_duplicates
from apfi.dates import PostingDate, posting_date
from apfi.extract.signals import looks_like_instruction
from apfi.money import quantize_cents
from apfi.policy import Policy
from apfi.reference.lookups import (
    ContractRecord, POLine, PurchaseOrder, Reference, VendorMatch, VendorRecord, name_key,
)
from apfi.text import normalize_document_number
from apfi.workflow.facts import InvoiceFacts, LineFacts

ZERO = Decimal("0")
CENT = Decimal("0.01")
GOODS = ("product", "equipment")
FREIGHT = ("freight", "delivery")
DEDUCTIONS = ("discount", "credit", "return")
BILL_TYPES = ("invoice", "credit_note")

#: How a vendor registered from its own invoice during a session is marked until Treasury verifies its bank
#: details (apfi.workflow.lifecycle.register_vendor).
UNVERIFIED_VENDOR = "unverified"


def money(value: Decimal | None) -> str:
    return "—" if value is None else f"${value:,.2f}" if value >= 0 else f"-${-value:,.2f}"


# ------------------------------------------------------------------------------------ inputs


@dataclass(frozen=True)
class DocumentEvidence:
    """What extraction and its deterministic verification established; stored with the extraction."""

    outcome: str                              # extracted | intake_failed | no_text_layer | ...
    intake: dict
    signals: tuple[dict, ...] = ()
    arithmetic: tuple[dict, ...] = ()
    confidence: dict | None = None
    notes: tuple[str, ...] = ()

    @classmethod
    def from_verification(cls, outcome: str, verification: dict) -> DocumentEvidence:
        return cls(outcome, verification.get("intake", {}), tuple(verification.get("signals", [])),
                   tuple(verification.get("arithmetic", [])), verification.get("confidence"),
                   tuple(verification.get("notes", [])))

    def signal_texts(self, kind: str) -> list[str]:
        return [s["text"] for s in self.signals if s.get("kind") == kind]


@dataclass(frozen=True)
class LineMatch:
    line: LineFacts
    kind: str                                 # goods | freight | tax | deduction | service
    po_line: POLine | None = None
    note: str = ""


@dataclass
class Analysis:
    doc_id: str
    facts: InvoiceFacts | None
    evidence: DocumentEvidence
    sha256: str | None
    as_of: date
    vendor_match: VendorMatch
    vendor: VendorRecord | None = None
    vendor_basis: str = ""
    po_number: str | None = None
    po_source: str | None = None              # printed | correction
    po: PurchaseOrder | None = None
    line_matches: list[LineMatch] = field(default_factory=list)
    contract_id: str | None = None
    contract: ContractRecord | None = None
    contract_basis: str = ""
    department: str | None = None
    department_basis: str = ""
    department_printed_unresolved: str | None = None
    posting: PostingDate | None = None
    purchase_type: str | None = None          # po_matched | non_po | credit_note
    freight: Decimal = ZERO
    original_doc_id: str | None = None
    original_problem: str = ""
    po_candidates: list[str] = field(default_factory=list)
    tax: dict = field(default_factory=dict)
    duplicate: DuplicateFinding | None = None
    payment_verified: str = ""                # Treasury's recorded verification of a payment-detail change

    @property
    def is_bill(self) -> bool:
        return self.facts is not None and self.facts.doc_type in BILL_TYPES

    @property
    def total(self) -> Decimal | None:
        return self.facts.total if self.facts else None


def _kind(line: LineFacts) -> str:
    if line.category in FREIGHT:
        return "freight"
    if line.category == "tax":
        return "tax"
    if line.category in DEDUCTIONS or (line.amount is not None and line.amount < 0):
        return "deduction"
    if line.category in GOODS:
        return "goods"
    return "service"


def _item_in_text(po: PurchaseOrder, text: str) -> POLine | None:
    upper = text.upper()
    found = [ln for ln in po.lines if re.search(rf"(?<![A-Z0-9]){re.escape(ln.item_code.upper())}(?![A-Z0-9])", upper)]
    return found[0] if len(found) == 1 else None


def match_line(po: PurchaseOrder, line: LineFacts) -> tuple[POLine | None, str]:
    if line.item_code:
        hit = po.line_for_item(line.item_code)
        if hit:
            return hit, f"item {line.item_code}"
    hit = _item_in_text(po, line.description)
    if hit:
        return hit, f"item code {hit.item_code} in the description"
    same = [ln for ln in po.lines if name_key(ln.description) == name_key(line.description)]
    if len(same) == 1:
        return same[0], "same description"
    return None, "no PO line with this item"


def unit_price_of(line: LineFacts) -> Decimal | None:
    if line.unit_price is not None:
        return line.unit_price
    if line.amount is not None and line.quantity:
        return line.amount / line.quantity
    return None


def po_candidates(ref: Reference, facts: InvoiceFacts, vendor: VendorRecord, doc_id: str) -> list[str]:
    """Open POs of this vendor on which every billed item appears, received and not yet invoiced, at exactly
    the billed unit price (POL-AP 4.2: the evidence for adding a missing PO number must be unambiguous)."""
    goods = [ln for ln in facts.lines if _kind(ln) == "goods"]
    if not goods:
        return []
    found = []
    for po in ref.open_purchase_orders(vendor.vendor_id, exclude_doc=doc_id):
        ok = True
        for ln in goods:
            po_line, _ = match_line(po, ln)
            price = unit_price_of(ln)
            if not (po_line and ln.quantity is not None and price is not None
                    and ln.quantity <= po_line.open_to_invoice and price == po_line.unit_price):
                ok = False
                break
        if ok:
            found.append(po.po_number)
    return found


# ------------------------------------------------------------------------------------ analysis


def analyze(ref: Reference, policy: Policy, *, doc_id: str, facts: InvoiceFacts | None, evidence: DocumentEvidence,
            sha256: str | None, corrections: dict[str, str] | None = None) -> Analysis:
    corrections = corrections or {}
    as_of = ref.as_of()
    if facts is None:
        return Analysis(doc_id, None, evidence, sha256, as_of, VendorMatch("not_found", None, note="nothing was read"))
    match = ref.resolve_vendor(facts.vendor_name, facts.vendor_tax_id, facts.remit_lines)
    a = Analysis(doc_id, facts, evidence, sha256, as_of, match)
    if corrections.get("vendor_id") and ref.vendor(corrections["vendor_id"]):
        a.vendor, a.vendor_basis = ref.vendor(corrections["vendor_id"]), "confirmed by a person (correction)"
    elif match.found:
        a.vendor, a.vendor_basis = match.vendor, f"matched by {', '.join(match.basis)}"

    # Purchase order: a correction replaces the printed number; only one PO per invoice is supported.
    if corrections.get("po_number"):
        a.po_number, a.po_source = corrections["po_number"].strip().upper(), "correction"
    elif facts.po_numbers:
        a.po_number, a.po_source = facts.po_numbers[0].strip().upper(), "printed"
    a.po = ref.purchase_order(a.po_number, exclude_doc=doc_id) if a.po_number else None

    for line in facts.lines:
        kind = _kind(line)
        if a.po and kind in ("goods", "service"):
            po_line, note = match_line(a.po, line)
            a.line_matches.append(LineMatch(line, "goods" if po_line else kind, po_line, note))
        else:
            a.line_matches.append(LineMatch(line, kind))
    a.freight = (facts.freight or ZERO) + sum((m.line.amount or ZERO for m in a.line_matches if m.kind == "freight"),
                                              ZERO)

    # Contract or engagement.
    if corrections.get("contract_id"):
        a.contract_id, a.contract_basis = corrections["contract_id"].strip().upper(), "correction"
    elif facts.contract_refs:
        a.contract_id, a.contract_basis = facts.contract_refs[0].strip().upper(), "printed"
    if a.contract_id:
        a.contract = ref.contract(a.contract_id, exclude_doc=doc_id)
    elif a.vendor and not a.po_number and facts.total is not None:
        # Not printed: linked only when the vendor has exactly one active contract whose fixed monthly fee is
        # exactly this invoice's total (a recurring bill such as rent), never on a guess.
        active = [c for c in ref.contracts_for_vendor(a.vendor.vendor_id, exclude_doc=doc_id)
                  if c.status == "active" and c.monthly_amount is not None]
        if len(active) == 1 and active[0].monthly_amount == facts.total:
            a.contract, a.contract_id = active[0], active[0].contract_id
            a.contract_basis = "the vendor's only active contract, whose monthly fee equals the total"

    # Department: a correction, the printed cost center, the contract, the PO, then the vendor's default.
    printed_dept = ref.department_for(facts.cost_center) if facts.cost_center else None
    if facts.cost_center and not printed_dept:
        a.department_printed_unresolved = facts.cost_center
    attention_dept = ref.department_for(facts.attention) if facts.attention and not facts.cost_center else None
    for dept, basis in ((corrections.get("department"), "correction"),
                        (printed_dept, f"printed cost center {facts.cost_center!r}"),
                        (attention_dept, f"printed attention line {facts.attention!r}"),
                        (a.contract.department if a.contract else None, f"contract {a.contract_id}"),
                        (a.po.department if a.po else None, f"purchase order {a.po_number}"),
                        (a.vendor.default_department if a.vendor else None, "the vendor's default department")):
        if dept:
            a.department, a.department_basis = dept, basis
            break

    if facts.invoice_date:
        a.posting = posting_date(facts.invoice_date, ref.periods())

    if facts.doc_type == "credit_note":
        a.purchase_type = "credit_note"
        _resolve_original(ref, a)
    elif a.po_number:
        a.purchase_type = "po_matched"
    else:
        a.purchase_type = "non_po"
    if a.vendor and not a.po_number and facts.doc_type == "invoice":
        a.po_candidates = po_candidates(ref, facts, a.vendor, doc_id)
    a.tax = analyze_tax(ref, policy, a)
    if a.is_bill:
        a.duplicate = check_duplicates(ref, facts, vendor_id=a.vendor.vendor_id if a.vendor else None,
                                       doc_id=doc_id, sha256=sha256,
                                       min_signals=policy.duplicates.core_number_min_signals)
    return a


def _resolve_original(ref: Reference, a: Analysis) -> None:
    facts = a.facts
    if not facts.original_invoice_refs:
        a.original_problem = "no original invoice is referenced"
        return
    if not a.vendor:
        a.original_problem = "the vendor is not established"
        return
    rows = []
    for number in facts.original_invoice_refs:
        try:
            rows += ref.invoice_by_number(a.vendor.vendor_id, normalize_document_number(number))
        except ValueError:
            continue
    posted = [r for r in rows if r["status"] in ("posted", "paid")]
    if len(posted) == 1:
        a.original_doc_id = posted[0]["doc_id"]
    elif not rows:
        a.original_problem = (f"original invoice {', '.join(facts.original_invoice_refs)} is not in the invoice "
                              "register for this vendor")
    elif not posted:
        a.original_problem = (f"original invoice {rows[0]['doc_id']} is {rows[0]['status']}, not posted: a credit "
                              "is recorded only against a posted invoice")
    else:
        a.original_problem = "the reference matches more than one posted invoice"


def analyze_tax(ref: Reference, policy: Policy, a: Analysis) -> dict:
    """POL-TAX: the expected rate, the taxable base as printed, what was charged, and any use tax to accrue."""
    facts = a.facts
    taxable = set(policy.tax.taxable_line_categories)
    base = sum((m.line.amount for m in a.line_matches if m.line.category in taxable and m.line.amount is not None),
               ZERO)
    exempt = bool(a.vendor and a.vendor.tax_exempt_purchase)
    home = ref.tax_rate(policy.home_jurisdiction) or ZERO
    rate = ZERO if exempt else home
    charged = facts.tax if facts.tax is not None else ZERO
    out = {"base": base, "rate": rate, "home_rate": home, "exempt": exempt, "charged": charged,
           "printed_rate": facts.tax_rate, "expected_tax": quantize_cents(rate * base), "use_tax": ZERO}
    if facts.doc_type == "invoice" and charged == 0 and base > 0 and not exempt and a.vendor:
        out["use_tax"] = quantize_cents(home * base)
    return out


# ------------------------------------------------------------------------------------ checks


def _ctl01(a: Analysis) -> ControlResult:
    intake = a.evidence.intake
    if a.evidence.outcome == "intake_failed" or intake.get("status", "ok") != "ok":
        return result("CTL-01", "fail", f"The file was refused at intake: {intake.get('status')} "
                      f"({intake.get('detail', '')}). It was not sent to the AI.",
                      resolution="Ask the vendor for a standard, unprotected PDF, Word or Excel invoice.",
                      evidence={"expected": "a readable, unprotected document", "actual": intake.get("status"),
                                "source": "intake"})
    if a.evidence.outcome == "no_text_layer":
        return result("CTL-01", "fail", "The document has no readable text layer (a scan or an image), so values "
                      "read from it could not be verified. It was not sent to the AI.",
                      resolution="A person enters the invoice from the image, or the vendor sends a text PDF.",
                      evidence={"expected": "a text layer", "actual": "none", "source": "intake"})
    if a.facts is None:
        return result("CTL-01", "fail", f"No extraction is available ({a.evidence.outcome}).",
                      resolution="Retry extraction when AI is available, or enter the invoice manually.",
                      evidence={"expected": "an extraction", "actual": a.evidence.outcome, "source": "extraction"})
    if not a.is_bill:
        kind = a.facts.doc_type.replace("_", " ")
        return result("CTL-01", "fail", f"This document is a {kind}, not a bill. Statements, quotes and reminders "
                      "are filed for reference and never posted.",
                      resolution="File it for reference and reject it from the AP queue; check the invoices it "
                                 "mentions are already in the register.",
                      evidence={"expected": "invoice or credit note", "actual": a.facts.doc_type,
                                "source": "document title"}, severity="medium")
    if intake.get("text_layer") == "partial":
        return result("CTL-01", "review", "Some pages have no readable text layer; values on them were not verified.",
                      resolution="Check the pages without text against the extracted values.",
                      evidence={"expected": "text on every page", "actual": "partial", "source": "intake"})
    return result("CTL-01", "pass", f"A readable {intake.get('source_format', 'document')} with a text layer; "
                  f"document type {a.facts.doc_type.replace('_', ' ')}.",
                  evidence={"expected": "a readable bill", "actual": a.facts.doc_type, "source": "intake"})


def _ctl02(a: Analysis, policy: Policy, company: dict) -> ControlResult:
    f = a.facts
    missing = [name for name, value in (("vendor name", f.vendor_name), ("document number", f.invoice_number),
                                        ("document date", f.invoice_date), ("total", f.total)) if value in (None, "")]
    problems = [f"{', '.join(missing)} not printed or not readable"] if missing else []
    company_name = company.get("name", "")
    company_keys = {name_key(n) for n in (company_name, company.get("short_name", "")) if n}
    if not f.bill_to_name:
        problems.append("the bill-to company is not printed")
    elif not any(k and k in name_key(f.bill_to_name) for k in company_keys):
        problems.append(f"the invoice is addressed to {f.bill_to_name!r}, not to {company_name}")
    po_required = bool(a.vendor and (a.vendor.po_required or a.vendor.category in policy.po.required_categories))
    resolution = "Request the missing information from the vendor; amounts are never changed (POL-AP 4.3)."
    if f.doc_type == "invoice" and po_required and not a.po_number:
        problems.append(f"a PO number is required for {a.vendor.category} purchases and none is printed")
        if len(a.po_candidates) == 1:
            resolution = (f"{a.po_candidates[0]} is the only open PO of this vendor with every billed item, "
                          "received and not yet invoiced, at exactly the billed price. An AP Clerk may add it as a "
                          "recorded correction with that evidence; the invoice is then validated again (POL-AP 4.2).")
        elif a.po_candidates:
            resolution = (f"Several open POs could match ({', '.join(a.po_candidates)}); ask the vendor or the "
                          "requester which PO this invoice is for.")
        else:
            resolution = "No open, received PO matches; ask the vendor and Purchasing for the PO number."
    if f.doc_type == "credit_note" and not f.original_invoice_refs:
        problems.append("a credit note must reference its original invoice (POL-AP 13.1)")
    evidence = {"expected": "vendor, number, date, total, bill-to" + (", PO number" if po_required else ""),
                "actual": "; ".join(problems) or "all printed", "source": "extraction",
                "po_candidates": a.po_candidates}
    if problems:
        return result("CTL-02", "fail", "Required information is missing: " + "; ".join(problems) + ".",
                      resolution=resolution, evidence=evidence)
    return result("CTL-02", "pass", "Vendor, number, date, total and bill-to company are printed"
                  + (f"; PO {a.po_number} ({a.po_source})" if a.po_number else "") + ".", evidence=evidence)


def _ctl03(a: Analysis, others_block: bool) -> ControlResult:
    conf = a.evidence.confidence or {}
    level = conf.get("level")
    low = conf.get("low_reasons") or (conf.get("reasons", []) if level == "LOW" else [])
    evidence = {"expected": "every key value verified against the text layer", "actual": level,
                "source": "deterministic verification", "reasons": conf.get("reasons", [])}
    problems = list(a.facts.problems)
    extraction_low = [r for r in low if not r.startswith("[document]")]
    if extraction_low or problems:
        return result("CTL-03", "fail", "Values read from the document could not all be verified: "
                      + "; ".join(extraction_low + problems) + ".",
                      resolution="A person checks the document; re-extract, or reject and ask for a clean copy. "
                                 "LOW confidence never posts (POL-AI 3.1).", evidence=evidence)
    if level == "LOW" and not others_block:
        # Safety net: a LOW reason owned by another control must have stopped posting there.
        return result("CTL-03", "fail", "Confidence is LOW (" + "; ".join(low) + ") and LOW never posts.",
                      resolution="A person reviews the document.", evidence=evidence)
    if level == "LOW":
        return result("CTL-03", "pass", "Every value was read as printed; the document-level findings that make "
                      "confidence LOW are judged by the controls that own them (CTL-01, CTL-07, CTL-17).",
                      evidence=evidence)
    if level == "MEDIUM":
        return result("CTL-03", "review", "Confidence is MEDIUM: " + "; ".join(conf.get("reasons", [])) + ".",
                      resolution="Glance at the listed values against the document before approving.",
                      evidence=evidence)
    return result("CTL-03", "pass", "Every key value was verified on its page (confidence HIGH).", evidence=evidence)


def _ctl04(a: Analysis) -> ControlResult:
    m = a.vendor_match
    if a.vendor is None:
        if m.status == "ambiguous":
            return result("CTL-04", "fail", f"The vendor cannot be identified with certainty: {m.note}.",
                          resolution="An AP Clerk confirms the vendor among "
                                     f"{', '.join(m.candidates)} with the vendor master, recorded as a correction.",
                          route="ap_clerk", evidence={"expected": "one vendor", "actual": list(m.candidates),
                                                      "source": "vendor master"})
        return result("CTL-04", "fail", f"No vendor in the vendor master matches {a.facts.vendor_name!r} "
                      "(name, tax ID or remit-to address). This is missing reference information, not a confirmed "
                      "error on the invoice: the vendor cannot be verified, and invoices are processed only for "
                      "onboarded vendors.",
                      resolution="Hold the invoice; the requesting department starts vendor onboarding (POL-VND 2). "
                                 "Contact details printed on this invoice are not used for verification.",
                      evidence={"expected": "a vendor in the master", "actual": a.facts.vendor_name,
                                "source": "vendor master"})
    v = a.vendor
    if v.status != "active":
        return result("CTL-04", "fail", f"{v.legal_name} ({v.vendor_id}) is {v.status}: "
                      + ("no new invoices are accepted until it is reactivated." if v.status == "inactive"
                         else "no invoices are processed or paid; the Controller decides any exception."),
                      resolution="Reject, or ask the Controller to review the vendor's status.",
                      evidence={"expected": "active", "actual": v.status, "source": "vendor master"},
                      route="controller")
    if m.conflicts:
        return result("CTL-04", "review", f"{v.legal_name} ({v.vendor_id}) {a.vendor_basis}, but "
                      + "; ".join(m.conflicts) + ".", resolution="Confirm the vendor's identity before approval.",
                      evidence={"expected": v.tax_id, "actual": a.facts.vendor_tax_id, "source": "vendor master"})
    if v.risk == UNVERIFIED_VENDOR:
        return result("CTL-04", "review", f"{v.legal_name} ({v.vendor_id}) was registered in this session from its "
                      "own invoice and approved for processing; it has not been verified independently.",
                      resolution="The approver confirms the vendor is legitimate; payment waits for Treasury to "
                                 "verify the bank details with the vendor (CTL-05).",
                      evidence={"expected": "an onboarded vendor", "actual": f"{v.vendor_id}, registered in session",
                                "source": "session registration"})
    return result("CTL-04", "pass", f"{v.legal_name} ({v.vendor_id}), {a.vendor_basis}; status active.",
                  evidence={"expected": "an active vendor", "actual": v.vendor_id, "source": "vendor master"})


_ZIP = re.compile(r"\b(\d{5})(?:-\d{4})?\b")


def _ctl05(a: Analysis) -> ControlResult:
    if a.vendor is None:
        return result("CTL-05", "not_applicable", "Payment details are compared once the vendor is identified "
                      "(CTL-04).")
    v, f = a.vendor, a.facts
    if v.risk == UNVERIFIED_VENDOR:
        if a.payment_verified:
            return result("CTL-05", "pass", f"Treasury verified the bank details of {v.legal_name}: "
                          f"{a.payment_verified}.", evidence={"expected": "verified bank details",
                                                              "actual": a.payment_verified, "source": "payment holds"})
        return result("CTL-05", "fail", f"{v.legal_name} was registered in this session and has no verified bank "
                      "account on file. The invoice may be approved and posted, but it is not paid until Treasury "
                      "verifies the bank details with the vendor.",
                      resolution="Treasury confirms the bank details through an independently sourced contact "
                                 "(never one printed on the invoice), records the account's last four digits, and "
                                 "releases the payment hold (POL-VND 4).",
                      evidence={"expected": "a verified bank account on file", "actual": "none on file",
                                "source": "session registration"})
    findings = []
    requests = list(f.payment_change_texts) + [t for t in a.evidence.signal_texts("payment_change")
                                               if t not in f.payment_change_texts]
    if requests:
        findings.append("the document asks to change where payments are sent")
    if f.bank_last4 and f.bank_last4 != v.bank_last4:
        findings.append(f"bank account ending {f.bank_last4} is printed; the verified account on file ends "
                        f"{v.bank_last4}")
    printed_zips = {z for line in f.remit_lines for z in _ZIP.findall(line)}
    master_zips = {z for line in v.remit_lines for z in _ZIP.findall(line)}
    if printed_zips and master_zips and not printed_zips & master_zips:
        findings.append(f"the remit-to address ({'; '.join(f.remit_lines)}) differs from the master")
    if findings and a.payment_verified:
        return result("CTL-05", "pass", "The payment-detail change on this invoice was verified by Treasury: "
                      f"{a.payment_verified}.", evidence={"expected": f"account ending {v.bank_last4}",
                                                         "actual": a.payment_verified, "source": "payment holds"})
    evidence = {"expected": f"account ending {v.bank_last4}; remit to {' | '.join(v.remit_lines)}",
                "actual": f"account ending {f.bank_last4 or 'not printed'}"
                          + (f"; change requested: {requests[0][:160]}" if requests else ""),
                "source": "vendor master"}
    if findings:
        return result("CTL-05", "fail", "Payment instructions differ from the vendor master: " + "; ".join(findings)
                      + ". The invoice may be approved and posted, but it is not paid until Treasury verifies the "
                        "change with the vendor through the contact on file.",
                      resolution="Treasury calls the vendor at the phone number already on file (never one printed "
                                 "on the request), records who confirmed it, then updates the master and releases the "
                                 "payment hold; if it cannot be verified, payment goes to the account on file or not "
                                 "at all (POL-VND 4).", evidence=evidence)
    return result("CTL-05", "pass", "No change of payment details is requested"
                  + (f"; the printed account ending {f.bank_last4} matches the master." if f.bank_last4 else
                     "; payment goes to the account on file."), evidence=evidence)


def _ctl06(a: Analysis) -> ControlResult:
    d = a.duplicate
    if d is not None and d.outcome == "possible" and a.vendor is None:
        return result("CTL-06", "review", d.explanation, evidence=d.evidence,
                      resolution="Compare the two documents; once the vendor is identified the invoice is checked "
                                 "again and an exact repeat is rejected as a duplicate (POL-AP 8.2).")
    if d is None or d.outcome == "not_checked":
        if a.vendor is None:
            return result("CTL-06", "not_applicable", "Duplicates are checked once the vendor is identified (CTL-04).")
        return result("CTL-06", "not_applicable", d.explanation if d else "Not a bill.")
    if d.outcome == "duplicate":
        return result("CTL-06", "fail", d.explanation, evidence=d.evidence,
                      resolution="The AP Manager confirms and the invoice is rejected as a duplicate; it is never "
                                 "posted or paid (POL-AP 8.3).")
    if d.outcome == "possible":
        return result("CTL-06", "review", d.explanation, evidence=d.evidence,
                      resolution="The AP Manager compares the two documents before approval (POL-AP 8.2).")
    return result("CTL-06", "pass", d.explanation, evidence=d.evidence)


_LINE_CHECK = re.compile(r"line_items\[(\d+)\] extension")


def _check_label(name: str) -> str:
    """ "line_items[1] extension" -> "line 2: quantity x unit price" (people count lines from 1)."""
    m = _LINE_CHECK.fullmatch(name)
    return f"line {int(m[1]) + 1}: quantity x unit price" if m else name


def _ctl07(a: Analysis) -> ControlResult:
    checks = [c for c in a.evidence.arithmetic if not c.get("name", "").startswith("tax rate")]
    failed = [c for c in checks if c.get("status") == "fail"]
    evidence = {"expected": "printed amounts reconcile", "source": "printed amounts",
                "checks": [{k: c.get(k) for k in ("name", "printed", "derived", "difference", "status")} for c in checks]}
    if failed:
        detail = "; ".join(f"{_check_label(c.get('name', ''))}: printed {c.get('printed')}, calculated "
                           f"{c.get('derived')}" for c in failed)
        evidence["actual"] = detail
        return result("CTL-07", "fail", f"The printed amounts do not reconcile: {detail}.", evidence=evidence,
                      resolution="Reject and request a corrected invoice from the vendor; the printed amounts are "
                                 "never changed (POL-AP 4.3).")
    evidence["actual"] = "all reconcile"
    passed = sum(1 for c in checks if c.get("status") == "pass")
    return result("CTL-07", "pass", f"The printed amounts reconcile ({passed} checks).", evidence=evidence)


def _ctl08(a: Analysis, policy: Policy) -> ControlResult:
    t, f = a.tax, a.facts
    tol = policy.tax.amount_tolerance
    rate_checks = [c for c in a.evidence.arithmetic if c.get("name", "").startswith("tax rate")
                   and c.get("status") == "fail"]
    evidence = {"expected": f"rate {t['rate']:.2%} on taxable base {money(t['base'])} = {money(t['expected_tax'])}",
                "actual": f"tax charged {money(t['charged'])}"
                          + (f" at a printed rate of {t['printed_rate']:.2%}" if t["printed_rate"] is not None else ""),
                "source": f"tax table ({policy.home_jurisdiction}), vendor master",
                "use_tax": str(t["use_tax"])}
    if f.doc_type == "credit_note":
        return result("CTL-08", "not_applicable", "Tax on a credit note follows the original invoice.",
                      evidence=evidence)
    problems = []
    if t["charged"] > 0:
        if t["exempt"]:
            problems.append(f"tax of {money(t['charged'])} is charged on an exempt purchase (exemption certificate "
                            "on file with this vendor)")
        else:
            if t["printed_rate"] is not None and t["printed_rate"] != t["rate"]:
                problems.append(f"the printed rate {t['printed_rate']:.2%} is not the {policy.home_jurisdiction} rate "
                                f"{t['rate']:.2%}")
            if abs(t["charged"] - t["expected_tax"]) > tol:
                problems.append(f"tax {money(t['charged'])} is not {t['rate']:.2%} of the taxable base "
                                f"{money(t['base'])} ({money(t['expected_tax'])})")
    problems += [f"{c.get('name')}: printed {c.get('printed')}, calculated {c.get('derived')}" for c in rate_checks]
    if problems:
        return result("CTL-08", "fail", "Sales tax is wrong: " + "; ".join(problems) + ".", evidence=evidence,
                      resolution="Reject and request a corrected invoice (POL-TAX 3.2).")
    if t["use_tax"] > 0:
        return result("CTL-08", "pass", f"No tax was charged on taxable goods of {money(t['base'])}: use tax of "
                      f"{money(t['use_tax'])} at {t['home_rate']:.2%} is accrued (POL-TAX 4.1).", evidence=evidence)
    if t["charged"] > 0:
        return result("CTL-08", "pass", f"Tax of {money(t['charged'])} is {t['rate']:.2%} of the taxable base "
                      f"{money(t['base'])}.", evidence=evidence)
    reason = "the purchase is exempt" if t["exempt"] else "nothing billed is taxable"
    return result("CTL-08", "pass", f"No tax charged and none due: {reason}.", evidence=evidence)


def _ctl09(a: Analysis) -> ControlResult:
    if not a.po_number:
        return result("CTL-09", "not_applicable", "No purchase order is referenced.")
    evidence = {"expected": f"an open PO issued to {a.vendor.vendor_id if a.vendor else 'the vendor'}",
                "source": "purchase orders", "po_number": a.po_number, "po_source": a.po_source}
    if len(a.facts.po_numbers) > 1 and a.po_source == "printed":
        evidence["actual"] = ", ".join(a.facts.po_numbers)
        return result("CTL-09", "fail", f"More than one PO is printed ({', '.join(a.facts.po_numbers)}); an invoice "
                      "is matched against one PO.", evidence=evidence,
                      resolution="Ask the vendor to bill each PO separately.")
    if a.po is None:
        evidence["actual"] = "not found"
        return result("CTL-09", "fail", f"Purchase order {a.po_number} does not exist in the purchase-order "
                      "reference data, so it cannot be verified (missing reference information, not a confirmed "
                      "mismatch).", evidence=evidence,
                      resolution="Check the PO number with the vendor and Purchasing.")
    problems = []
    if a.vendor and a.po.vendor_id != a.vendor.vendor_id:
        problems.append(f"it was issued to {a.po.vendor_id}, not {a.vendor.vendor_id}")
    if a.po.status != "open":
        problems.append(f"it is {a.po.status}")
    evidence["actual"] = f"{a.po.vendor_id}, {a.po.status}"
    if problems:
        return result("CTL-09", "fail", f"Purchase order {a.po_number} cannot be billed: " + "; ".join(problems) + ".",
                      evidence=evidence, resolution="Purchasing confirms the correct PO or reopens it.")
    return result("CTL-09", "pass", f"PO {a.po_number} is open and was issued to {a.po.vendor_id} on "
                  f"{a.po.order_date.isoformat()} (approved by {a.po.approved_by}).", evidence=evidence)


def _po_usable(a: Analysis) -> bool:
    return bool(a.po and a.vendor and a.po.vendor_id == a.vendor.vendor_id and a.po.status == "open")


def _ctl10(a: Analysis, policy: Policy) -> ControlResult:
    if not a.po_number:
        return result("CTL-10", "not_applicable", "No purchase order is referenced.")
    if not _po_usable(a):
        return result("CTL-10", "not_applicable", "Matching waits for a valid PO (CTL-09).")
    pct, limit, freight_cap = policy.match.price_tolerance_pct, policy.match.price_tolerance_amount, \
        policy.match.freight_allowance
    problems, rows, variance = [], [], ZERO
    for m in a.line_matches:
        if m.kind != "goods":
            if m.kind == "service":
                problems.append(f"line {m.line.index + 1} ({m.line.description[:60]}) is not on the PO")
            continue
        ln, pl = m.line, m.po_line
        price = unit_price_of(ln)
        if ln.quantity is None or price is None:
            problems.append(f"line {ln.index + 1}: quantity or unit price not printed, so it cannot be matched")
            continue
        ordered_open = pl.quantity - pl.invoiced
        rows.append({"line": ln.index + 1, "item": pl.item_code, "po_line": pl.line_no, "billed_qty": str(ln.quantity),
                     "ordered_open": str(ordered_open), "billed_price": str(price), "po_price": str(pl.unit_price)})
        if ln.quantity > ordered_open:
            problems.append(f"{pl.item_code}: {ln.quantity} billed, but only {ordered_open} of {pl.quantity} ordered "
                            "remain to be invoiced")
        if price > pl.unit_price * (1 + pct):
            problems.append(f"{pl.item_code}: unit price {money(price)} is above the PO price {money(pl.unit_price)} "
                            f"by more than {pct:.0%}")
        variance += (price - pl.unit_price) * ln.quantity
    variance = quantize_cents(variance)
    if variance > limit:
        problems.append(f"the price variance on the invoice is {money(variance)}, above the {money(limit)} tolerance")
    if a.freight > 0:
        if a.po.freight_terms != "prepay_and_add":
            problems.append(f"freight of {money(a.freight)} is billed, but the PO's freight terms are "
                            f"{a.po.freight_terms.replace('_', ' ')}")
        elif a.freight > freight_cap:
            problems.append(f"freight of {money(a.freight)} exceeds the {money(freight_cap)} allowance")
    evidence = {"expected": f"PO prices within {pct:.0%} per unit and {money(limit)} in total; quantities within "
                            "the order", "actual": "; ".join(problems) or "within tolerance", "source": f"PO {a.po_number}",
                "lines": rows, "price_variance": str(variance), "freight": str(a.freight)}
    if problems:
        return result("CTL-10", "fail", "The invoice does not match the purchase order: " + "; ".join(problems) + ".",
                      evidence=evidence, resolution="Purchasing obtains a credit note or corrected invoice from the "
                                                    "vendor, or issues an approved PO change (POL-AP 7.2).")
    note = f"; price variance {money(variance)} posted to purchase price variance" if variance else ""
    return result("CTL-10", "pass", f"Every billed item is on PO {a.po_number} at its price and within the ordered "
                  f"quantity{note}" + (f"; freight {money(a.freight)} as the PO allows" if a.freight else "") + ".",
                  evidence=evidence)


def _ctl11(a: Analysis) -> ControlResult:
    if not a.po_number:
        return result("CTL-11", "not_applicable", "No purchase order is referenced.")
    if not _po_usable(a):
        return result("CTL-11", "not_applicable", "The receipt check waits for a valid PO (CTL-09).")
    problems, rows = [], []
    for m in a.line_matches:
        if m.kind != "goods" or m.line.quantity is None:
            continue
        pl = m.po_line
        rows.append({"item": pl.item_code, "billed": str(m.line.quantity), "received": str(pl.received),
                     "already_invoiced": str(pl.invoiced), "open_to_invoice": str(pl.open_to_invoice)})
        if m.line.quantity > pl.open_to_invoice:
            problems.append(f"{pl.item_code}: {m.line.quantity} billed, {pl.received} received, {pl.invoiced} already "
                            f"invoiced ({pl.open_to_invoice} open)")
    evidence = {"expected": "billed quantity ≤ received and not yet invoiced", "source": "goods receipts",
                "actual": "; ".join(problems) or "covered", "lines": rows}
    if problems:
        return result("CTL-11", "fail", "Billed quantities exceed what was received and not yet invoiced: "
                      + "; ".join(problems) + ".", evidence=evidence,
                      resolution="Hold until the goods are received, or ask the vendor to bill only what shipped.")
    if not rows:
        return result("CTL-11", "not_applicable", "No billed goods to compare with receipts.", evidence=evidence)
    return result("CTL-11", "pass", "Every billed quantity was received and not yet invoiced.", evidence=evidence)


def _ctl12(a: Analysis) -> ControlResult:
    f = a.facts
    if _po_usable(a):
        value = sum(((m.line.quantity or ZERO) * m.po_line.unit_price for m in a.line_matches if m.kind == "goods"),
                    ZERO)
        value = quantize_cents(value)
        evidence = {"expected": f"at most the PO's remaining {money(a.po.remaining)}", "actual": money(value),
                    "source": f"PO {a.po_number}", "po_total": str(a.po.total), "remaining": str(a.po.remaining)}
        if value > a.po.remaining:
            return result("CTL-12", "fail", f"Billed goods valued at PO prices ({money(value)}) exceed the PO's "
                          f"remaining balance {money(a.po.remaining)} of {money(a.po.total)}.", evidence=evidence,
                          resolution="Purchasing issues an approved PO change or the vendor corrects the invoice.")
        return result("CTL-12", "pass", f"PO {a.po_number} has {money(a.po.remaining)} remaining of "
                      f"{money(a.po.total)}; this invoice uses {money(value)} at PO prices.", evidence=evidence)
    if a.contract_id and a.contract is None:
        return result("CTL-12", "not_applicable", f"Contract {a.contract_id} is not on file (CTL-13).")
    c = a.contract
    if c is None or a.vendor is None or c.vendor_id != a.vendor.vendor_id or f.total is None:
        return result("CTL-12", "not_applicable", "No PO or contract balance applies.")
    problems, reviews = [], []
    if f.total > c.remaining:
        problems.append(f"the total {money(f.total)} exceeds the remaining {money(c.remaining)} of the "
                        f"{money(c.not_to_exceed)} not-to-exceed amount")
    period = f.service_period
    if period:
        if period[0] < c.start_date or period[1] > c.end_date:
            problems.append(f"the service period {period[0].isoformat()} to {period[1].isoformat()} is outside the "
                            f"contract term {c.start_date.isoformat()} to {c.end_date.isoformat()}")
    elif f.invoice_date and not (c.start_date <= f.invoice_date <= c.end_date):
        problems.append(f"the invoice date {f.invoice_date.isoformat()} is outside the contract term and no service "
                        "period is printed")
    if c.billing == "monthly" and c.monthly_amount is not None and f.total > c.monthly_amount:
        reviews.append(f"the total {money(f.total)} is above the contract's monthly fee {money(c.monthly_amount)}")
    evidence = {"expected": f"within {money(c.remaining)} remaining and the term {c.start_date} to {c.end_date}",
                "actual": f"{money(f.total)}" + (f", service {period[0]} to {period[1]}" if period else ""),
                "source": f"contract {c.contract_id}", "not_to_exceed": str(c.not_to_exceed),
                "consumed": str(c.consumed)}
    if problems:
        return result("CTL-12", "fail", f"Contract {c.contract_id}: " + "; ".join(problems) + ".", evidence=evidence,
                      resolution="The contract owner extends or amends the contract, or the vendor corrects the "
                                 "invoice.")
    if reviews:
        return result("CTL-12", "review", f"Contract {c.contract_id}: " + "; ".join(reviews) + ".", evidence=evidence,
                      resolution="Confirm the extra amount with the contract owner before approval.")
    return result("CTL-12", "pass", f"Contract {c.contract_id} has {money(c.remaining)} remaining of "
                  f"{money(c.not_to_exceed)}, and the billing falls within its term.", evidence=evidence)


def _ctl13(a: Analysis, policy: Policy) -> ControlResult:
    f = a.facts
    if f.doc_type != "invoice" or a.po_number:
        return result("CTL-13", "not_applicable", "A PO-backed invoice or a credit note.")
    if a.vendor is None:
        return result("CTL-13", "not_applicable", "Decided once the vendor is identified (CTL-04).")
    if a.vendor.po_required or a.vendor.category in policy.po.required_categories:
        return result("CTL-13", "not_applicable", "This purchase requires a PO (CTL-02).")
    total = f.total
    evidence = {"expected": f"below {money(policy.non_po.allowed_below)}, under an active contract, or an exempt "
                            "category", "source": "vendor master, contracts", "category": a.vendor.category}
    if a.contract_id:
        c = a.contract
        if c is None:
            evidence["actual"] = f"{a.contract_id} not on file"
            return result("CTL-13", "fail", f"The referenced contract {a.contract_id} is not on file.",
                          evidence=evidence, resolution="Confirm the contract or engagement number with the vendor.")
        if c.vendor_id != a.vendor.vendor_id or c.status != "active":
            evidence["actual"] = f"{c.contract_id}: {c.vendor_id}, {c.status}"
            return result("CTL-13", "fail", f"Contract {c.contract_id} is {c.status} and belongs to {c.vendor_id}; it "
                          "cannot cover this invoice.", evidence=evidence,
                          resolution="Confirm the right contract with the vendor and the contract owner.")
        evidence["actual"] = f"contract {c.contract_id} ({a.contract_basis})"
        return result("CTL-13", "pass", f"Billed under {c.kind} {c.contract_id} ({c.description}), "
                      f"{a.contract_basis}.", evidence=evidence)
    if a.vendor.category in policy.non_po.exempt_categories:
        evidence["actual"] = f"exempt category {a.vendor.category}"
        return result("CTL-13", "pass", f"{a.vendor.category.capitalize()} bills do not need a PO (POL-AP 6.1).",
                      evidence=evidence)
    if total is not None and total < policy.non_po.allowed_below:
        evidence["actual"] = money(total)
        return result("CTL-13", "pass", f"{money(total)} is below the {money(policy.non_po.allowed_below)} limit for "
                      "purchases without a PO from an active vendor.", evidence=evidence)
    evidence["actual"] = money(total)
    return result("CTL-13", "fail", f"A purchase of {money(total)} without a PO or an active contract is not "
                  f"permitted (POL-AP 5.1, 6.1).", evidence=evidence,
                  resolution="Purchasing issues a PO (after the fact, approved under the purchasing matrix) or the "
                             "contract owner provides the contract.")


def required_approver(ref: Reference, a: Analysis) -> tuple[str | None, str]:
    total = a.total
    if total is None:
        return None, "no total"
    if a.purchase_type == "credit_note":
        return "ap_manager", ("a credit note reduces what is owed; the AP Manager approves it against the original "
                              "invoice (assumption: the matrix has no credit-note row)")
    applies = "po_matched" if a.purchase_type == "po_matched" else "non_po"
    amount = abs(total)
    for rule in ref.approval_rules():
        if rule.applies_to == applies and rule.minimum <= amount and (rule.maximum is None or amount <= rule.maximum):
            return rule.role, rule.note
    return None, f"no approval rule covers {money(amount)} for {applies}"


def _ctl14(ref: Reference, a: Analysis) -> ControlResult:
    role, note = required_approver(ref, a)
    if role is None:
        return result("CTL-14", "not_applicable", f"Approval routing is not possible: {note}.")
    persona = ref.personas().get(role)
    dept = f" for department {a.department}" if role == "department_head" and a.department else ""
    return result("CTL-14", "pass", f"Requires approval by the {persona.title if persona else role}{dept}: {note}",
                  route=role, evidence={"expected": role, "actual": money(a.total), "source": "approval matrix",
                                        "purchase_type": a.purchase_type, "department": a.department})


def _ctl15(a: Analysis) -> ControlResult:
    if a.facts.invoice_date is None:
        return result("CTL-15", "not_applicable", "The invoice date is not established (CTL-02).")
    p = a.posting
    evidence = {"expected": "an open period", "source": "period calendar",
                "invoice_date": a.facts.invoice_date.isoformat()}
    if p is None:
        evidence["actual"] = "no open period"
        return result("CTL-15", "fail", f"No open accounting period exists on or after the invoice date "
                      f"{a.facts.invoice_date.isoformat()}.", evidence=evidence,
                      resolution="The Controller opens the period, or the invoice waits for it.")
    evidence["actual"] = f"{p.period} ({p.posting_date.isoformat()})"
    if p.moved:
        return result("CTL-15", "pass", f"Posted in {p.period}: {p.note} (POL-CLOSE 1.3).", evidence=evidence)
    return result("CTL-15", "pass", f"Posted in {p.period}, which is open.", evidence=evidence)


def _ctl16(a: Analysis, coding, amounts_unreliable: str | None = None,
           po_unresolved: str | None = None) -> ControlResult:
    if a.vendor is None:
        detail = ""
        if coding is not None and coding.suggestions:
            s = coding.suggestions[0]
            detail = f" A coding of {s['account']}/{s['department']} is suggested ({s['rationale']}) for later."
        return result("CTL-16", "not_applicable", "Coding is confirmed once the vendor is identified (CTL-04)." + detail,
                      evidence={"suggestions": coding.suggestions if coding else []})
    if coding is None:
        return result("CTL-16", "not_applicable", "Nothing to code.")
    evidence = {"expected": "every amount coded by a rule or a confirmed suggestion", "source": "coding rules",
                "lines": [ln.as_dict() for ln in coding.lines], "treatments": coding.treatments,
                "suggestions": coding.suggestions}
    if coding.problems and amounts_unreliable:
        # One root cause is reported once: the coding cannot balance while the amounts it codes are in doubt.
        evidence["actual"] = "; ".join(coding.problems)
        return result("CTL-16", "not_applicable", "Coding is confirmed once the document's amounts are established "
                      f"({amounts_unreliable}); until then: " + "; ".join(coding.problems) + ".", evidence=evidence)
    if coding.problems and coding.waits_for_po and po_unresolved:
        # One root cause is reported once: the coding comes from the PO line the invoice does not yet reference.
        evidence["actual"] = "; ".join(coding.problems)
        return result("CTL-16", "not_applicable", f"Coding follows the PO line once a valid PO is referenced "
                      f"({po_unresolved}); a PO-backed purchase clears Goods Received Not Invoiced (coding guide "
                      "1.1).", evidence=evidence)
    if coding.problems:
        evidence["actual"] = "; ".join(coding.problems)
        return result("CTL-16", "fail", "The invoice cannot be coded: " + "; ".join(coding.problems) + ".",
                      evidence=evidence, resolution="An AP Clerk confirms the account and department.")
    if coding.needs_confirmation:
        evidence["actual"] = "suggested, not confirmed"
        return result("CTL-16", "fail", "The coding is a suggestion and must be confirmed by a person before approval "
                      "(POL-COD 1.4).", evidence=evidence,
                      resolution="An AP Clerk confirms or changes the suggested account and department.")
    evidence["actual"] = "; ".join(coding.treatments) or "coded"
    if a.department_printed_unresolved:
        return result("CTL-16", "review", f"The printed cost center {a.department_printed_unresolved!r} is not a "
                      f"known department; {a.department} ({a.department_basis}) is used.", evidence=evidence,
                      resolution="Confirm the department before approval.")
    return result("CTL-16", "pass", "Coded by rule: " + ("; ".join(coding.treatments) or "standard coding") + ".",
                  evidence=evidence)


def _ctl17(a: Analysis, policy: Policy) -> ControlResult:
    f, ev = a.facts, a.evidence
    blocking, review = [], []
    hidden = ev.intake.get("hidden_text") or []
    if hidden:
        blocking.append(f"{len(hidden)} hidden or invisible text fragment(s), e.g. "
                        f"{hidden[0].get('text', '')[:100]!r}")
    for warning in ev.intake.get("content_warnings") or []:
        blocking.append(warning)
    # As in the confidence rules (CTL-03), the model's word alone does not make text an injection attempt: it is
    # one when the deterministic scanner finds it or the text matches a known pattern. Anything else the model
    # reported is quoted for the approver, and never followed either way.
    scanned = ev.signal_texts("embedded_instruction")
    instructions = [t for t in f.embedded_instructions if looks_like_instruction(t) or t in scanned] \
        + [t for t in scanned if t not in f.embedded_instructions]
    model_only = [t for t in f.embedded_instructions if t not in instructions]
    if instructions:
        blocking.append(f"text addressed to an AI or the AP process (never followed): {instructions[0][:140]!r}")
    if model_only:
        review.append(f"text the AI reported as an instruction, which matches no known injection pattern (never "
                      f"followed): {model_only[0][:140]!r}")
    if ev.signal_texts("urgency"):
        review.append(f"pressure for urgent payment: {ev.signal_texts('urgency')[0][:120]!r}")
    if f.payment_change_texts or ev.signal_texts("payment_change"):
        review.append("a request to change payment details (see CTL-05)")
    if f.invoice_date and f.invoice_date > a.as_of:
        review.append(f"the invoice is dated {f.invoice_date.isoformat()}, after today ({a.as_of.isoformat()})")
    if f.invoice_date and f.due_date and f.due_date < f.invoice_date:
        review.append(f"the due date {f.due_date.isoformat()} is before the invoice date")
    if f.invoice_date and (a.as_of - f.invoice_date).days > policy.review.stale_invoice_days:
        review.append(f"the invoice is {(a.as_of - f.invoice_date).days} days old")
    if "revised" in f.flags:
        review.append("the invoice is marked as revised: confirm what it replaces")
    evidence = {"expected": "no suspicious indicators", "actual": "; ".join(blocking + review) or "none",
                "source": "document content and deterministic scanners"}
    if blocking:
        return result("CTL-17", "fail", "The document contains content that must be reviewed before it can be "
                      "processed: " + "; ".join(blocking + review) + ". Nothing in it is followed as an instruction.",
                      evidence=evidence,
                      resolution="The AP Manager reviews the file. If the bill is genuine, request a clean copy from "
                                 "the vendor through the contact on file; otherwise reject it.")
    if review:
        return result("CTL-17", "review", "Indicators to note before approval: " + "; ".join(review) + ".",
                      evidence=evidence, resolution="The approver reviews these indicators; they do not block on "
                                                    "their own (POL-VND 4.4).")
    return result("CTL-17", "pass", "No hidden content, embedded instructions, urgency or date anomalies.",
                  evidence=evidence)


def _ctl18(a: Analysis, policy: Policy) -> ControlResult:
    f = a.facts
    mixed = [p for p in f.problems if "more than one currency" in p]
    evidence = {"expected": policy.currency, "actual": f.currency or f"{policy.currency} (none stated)",
                "source": "printed amounts"}
    if mixed:
        return result("CTL-18", "fail", mixed[0].capitalize() + ".", evidence=evidence,
                      resolution="Ask the vendor for an invoice in one currency.")
    if f.effective_currency != policy.currency:
        return result("CTL-18", "fail", f"The invoice is in {f.effective_currency}; only {policy.currency} invoices "
                      "are processed (POL-AP 4.5).", evidence=evidence,
                      resolution="Treasury decides whether to pay in a foreign currency; otherwise request a "
                                 f"{policy.currency} invoice.")
    return result("CTL-18", "pass", f"Amounts are in {policy.currency}.", evidence=evidence)


def _ctl19(a: Analysis) -> ControlResult:
    if a.vendor is None or a.facts.terms_days is None:
        return result("CTL-19", "not_applicable", "Terms are compared when both the vendor and printed terms are known.")
    evidence = {"expected": a.vendor.terms_text, "actual": a.facts.terms_text, "source": "vendor master"}
    if a.facts.terms_days != a.vendor.terms_days:
        return result("CTL-19", "review", f"Printed terms {a.facts.terms_text!r} differ from the vendor master "
                      f"({a.vendor.terms_text}); the master's terms set the due date.", evidence=evidence,
                      resolution="No action needed to pay; update the master only through a vendor change.")
    return result("CTL-19", "pass", f"Printed terms agree with the vendor master ({a.vendor.terms_text}).",
                  evidence=evidence)


def run_controls(ref: Reference, policy: Policy, a: Analysis, coding) -> list[ControlResult]:
    """CTL-01..CTL-19 for one document, in catalog order. Without a usable extraction only CTL-01 runs."""
    first = _ctl01(a)
    if a.facts is None:
        return [first]
    if not a.is_bill:
        return [first]
    company = ref.company()
    results = [first, _ctl02(a, policy, company), None, _ctl04(a), _ctl05(a), _ctl06(a), _ctl07(a),
               _ctl08(a, policy), _ctl09(a), _ctl10(a, policy), _ctl11(a), _ctl12(a), _ctl13(a, policy),
               _ctl14(ref, a), _ctl15(a), None, _ctl17(a, policy), _ctl18(a, policy), _ctl19(a)]
    others_block = any(r is not None and r.blocks_posting for r in results)
    results[2] = _ctl03(a, others_block)
    unreliable = next((f"{r.control_id} {r.outcome}" for r in (results[2], results[6]) if r.outcome == "fail"), None)
    po_unresolved = next((f"{r.control_id} {r.outcome}" for r in (results[1], results[8]) if r.outcome == "fail"),
                         None)
    results[15] = _ctl16(a, coding, unreliable, po_unresolved)
    if results[15].blocks_posting and not others_block:
        results[2] = _ctl03(a, True)          # CTL-03's safety net counts every other blocking control
    if a.facts.doc_type == "credit_note" and a.original_problem:
        results.append(result("CTL-02", "fail", f"The credit note cannot be matched: {a.original_problem}.",
                              resolution="Process the original invoice first, or confirm the reference with the "
                                         "vendor.", evidence={"expected": "a posted original invoice",
                                                              "actual": a.original_problem, "source": "register"}))
        results = _merge_ctl02(results)
    return results


def _merge_ctl02(results: list[ControlResult]) -> list[ControlResult]:
    """Two CTL-02 results (the general one and the credit-note match) become one, failing if either fails."""
    both = [r for r in results if r.control_id == "CTL-02"]
    rest = [r for r in results if r.control_id != "CTL-02"]
    failed = [r for r in both if r.outcome == "fail"]
    merged = failed[0] if len(failed) == 1 else result(
        "CTL-02", "fail", " ".join(r.explanation for r in failed),
        resolution=" ".join(dict.fromkeys(r.resolution for r in failed)),
        evidence={"expected": failed[0].evidence.get("expected"),
                  "actual": "; ".join(str(r.evidence.get("actual")) for r in failed), "source": "extraction, register"})
    rest.insert(1, merged)
    return rest
