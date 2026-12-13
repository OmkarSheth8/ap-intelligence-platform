"""Read-only lookups over a session ledger's master data and history.

Every lookup answers what the records say and nothing more: a vendor is ``found``, ``not_found`` or
``ambiguous``; a missing PO or contract is ``None``. Nothing is guessed or created here.
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from apfi.money import from_cents
from apfi.text import normalize_name

#: Invoice statuses that commit a PO's quantities or a contract's balance: once a document is waiting for
#: approval it holds its claim, so two invoices cannot both be approved against the same remaining balance.
CONSUMING_STATUSES = ("pending_approval", "approved", "posted", "paid")
#: Statuses that never take part in duplicate detection: refused documents are not "already submitted".
NOT_SUBMITTED_STATUSES = ("received", "extraction_failed", "rejected", "duplicate")

_LEGAL_SUFFIXES = {"inc", "incorporated", "llc", "llp", "lp", "ltd", "limited", "co", "corp", "corporation",
                   "company", "pc", "pllc", "plc"}


def name_key(value: str | None) -> str:
    """A vendor name for comparison: normalized, a leading "the" and trailing legal suffixes removed."""
    words = normalize_name(value or "").split()
    if words and words[0] == "the":
        words = words[1:]
    while words and words[-1] in _LEGAL_SUFFIXES:
        words.pop()
    return " ".join(words)


def digits(value: str | None) -> str:
    return re.sub(r"\D", "", value or "")


def address_key(value: str | None) -> str:
    return normalize_name(value or "")


# ----------------------------------------------------------------------------------- records


@dataclass(frozen=True)
class VendorRecord:
    vendor_id: str
    legal_name: str
    aliases: tuple[str, ...]
    tax_id: str
    status: str
    category: str
    default_account: str
    default_department: str
    terms_days: int
    terms_text: str
    po_required: bool
    remit_lines: tuple[str, ...]
    bank_last4: str
    email: str
    risk: str
    taxable_goods: bool
    collects_tax: bool
    tax_exempt_purchase: bool
    invoice_prefix: str

    @property
    def names(self) -> tuple[str, ...]:
        return (self.legal_name, *self.aliases)


@dataclass(frozen=True)
class VendorMatch:
    status: str                              # found | not_found | ambiguous
    vendor: VendorRecord | None
    basis: tuple[str, ...] = ()              # what identified it: name, tax_id, remit_address
    candidates: tuple[str, ...] = ()         # vendor IDs when ambiguous
    note: str = ""
    conflicts: tuple[str, ...] = ()          # printed details that disagree with the master record

    @property
    def found(self) -> bool:
        return self.status == "found"


@dataclass(frozen=True)
class POLine:
    line_no: int
    item_code: str
    description: str
    quantity: Decimal
    uom: str
    unit_price: Decimal
    account: str
    amount: Decimal
    received: Decimal                        # goods received to date
    invoiced: Decimal                        # billed on invoices that hold a claim (CONSUMING_STATUSES)
    accrued: Decimal = Decimal("0")          # received with a receipt accrual in this ledger (Dr goods / Cr GRNI)

    @property
    def open_to_invoice(self) -> Decimal:
        """Received and not yet invoiced: the most a new invoice may bill (three-way match)."""
        return self.received - self.invoiced


@dataclass(frozen=True)
class PurchaseOrder:
    po_number: str
    vendor_id: str
    department: str
    order_date: date
    freight_terms: str
    approved_by: str
    status: str
    total: Decimal
    lines: tuple[POLine, ...]

    @property
    def invoiced_value_at_po_price(self) -> Decimal:
        return sum((ln.invoiced * ln.unit_price for ln in self.lines), Decimal("0"))

    @property
    def remaining(self) -> Decimal:
        return self.total - self.invoiced_value_at_po_price

    def line_for_item(self, item_code: str | None) -> POLine | None:
        key = (item_code or "").strip().upper()
        matches = [ln for ln in self.lines if key and ln.item_code.upper() == key]
        return matches[0] if len(matches) == 1 else None


@dataclass(frozen=True)
class ContractRecord:
    contract_id: str
    vendor_id: str
    kind: str
    description: str
    start_date: date
    end_date: date
    billing: str
    monthly_amount: Decimal | None
    not_to_exceed: Decimal
    department: str
    account: str
    status: str
    consumed: Decimal                        # invoices that hold a claim (CONSUMING_STATUSES)

    @property
    def remaining(self) -> Decimal:
        return self.not_to_exceed - self.consumed


# Only what was submitted *before* the document being checked: when two submissions of one invoice are
# validated again (a correction, a vendor registered later), the original never becomes the duplicate of its
# own copy. Submission order is insertion order (history is seeded first, then each document as received).
_BEFORE = "AND rowid < COALESCE((SELECT rowid FROM invoices WHERE doc_id = ?), 9223372036854775807)"


@dataclass(frozen=True)
class PriorInvoice:
    doc_id: str
    origin: str
    doc_type: str
    status: str
    invoice_number: str | None
    normalized_number: str | None
    core_number: str | None
    invoice_date: date | None
    total: Decimal | None
    sha256: str | None


@dataclass(frozen=True)
class Persona:
    role: str
    name: str
    title: str
    approval_limit: Decimal | None
    permissions: tuple[str, ...]


@dataclass(frozen=True)
class ApprovalRule:
    level: int
    role: str
    minimum: Decimal
    maximum: Decimal | None
    applies_to: str                          # po_matched | non_po
    note: str


@dataclass
class Reference:
    """Lookups over one ledger connection (read-only or read-write; nothing here writes)."""

    conn: sqlite3.Connection
    _vendors: list[VendorRecord] | None = field(default=None, repr=False)

    # ------------------------------------------------------------------- company and calendar

    def company(self) -> dict:
        row = self.conn.execute("SELECT value FROM meta WHERE key = 'company'").fetchone()
        return json.loads(row[0]) if row else {}

    def as_of(self) -> date:
        return date.fromisoformat(self.conn.execute("SELECT value FROM meta WHERE key = 'as_of'").fetchone()[0])

    def periods(self) -> dict[str, str]:
        return dict(self.conn.execute("SELECT period, status FROM periods").fetchall())

    # ------------------------------------------------------------------- vendors

    def vendors(self) -> list[VendorRecord]:
        if self._vendors is None:
            self._vendors = [self._vendor(r) for r in self.conn.execute("SELECT * FROM vendors ORDER BY vendor_id")]
        return self._vendors

    def refresh(self) -> None:
        self._vendors = None

    @staticmethod
    def _vendor(r: sqlite3.Row) -> VendorRecord:
        return VendorRecord(
            r["vendor_id"], r["legal_name"], tuple(a for a in r["aliases"].split(";") if a), r["tax_id"],
            r["status"], r["category"], r["default_account"], r["default_department"], r["terms_days"],
            r["terms_text"], bool(r["po_required"]), tuple(x.strip() for x in r["remit_lines"].split("|")),
            r["bank_last4"], r["email"], r["risk"], bool(r["taxable_goods"]), bool(r["collects_tax"]),
            bool(r["tax_exempt_purchase"]), r["invoice_prefix"])

    def vendor(self, vendor_id: str | None) -> VendorRecord | None:
        return next((v for v in self.vendors() if v.vendor_id == vendor_id), None)

    def resolve_vendor(self, name: str | None, tax_id: str | None = None,
                       address_lines: list[str] | tuple[str, ...] = ()) -> VendorMatch:
        """POL-VND 3.1: by legal or trade name, tax ID or remit-to address. Evidence that points to different
        vendors, or a name shared by several, is ambiguous until a person confirms it."""
        key = name_key(name)
        by_name = {v.vendor_id for v in self.vendors() if key and key in {name_key(n) for n in v.names}}
        tid = digits(tax_id)
        by_tax = {v.vendor_id for v in self.vendors() if len(tid) >= 6 and digits(v.tax_id) == tid}
        printed = {address_key(line) for line in address_lines if line and line.strip()}
        by_address = {v.vendor_id for v in self.vendors()
                      if len(v.remit_lines) > 1 and address_key(v.remit_lines[1]) in printed}

        evidence = [("name", by_name), ("tax_id", by_tax), ("remit_address", by_address)]
        decisive = [(kind, ids) for kind, ids in evidence if ids]
        if not decisive:
            return VendorMatch("not_found", None, note="no vendor in the master has this name, tax ID or "
                                                       "remit-to address")
        if len(by_name) > 1:
            return VendorMatch("ambiguous", None, ("name",), tuple(sorted(by_name)),
                               "the printed name matches more than one vendor")
        union = set().union(*(ids for _, ids in decisive))
        if len(union) > 1:
            named = ", ".join(f"{kind} → {'/'.join(sorted(ids))}" for kind, ids in decisive)
            return VendorMatch("ambiguous", None, tuple(k for k, _ in decisive), tuple(sorted(union)),
                               f"the printed details point to different vendors ({named})")
        vendor = self.vendor(union.pop())
        basis = tuple(kind for kind, _ in decisive)
        if not by_name and key:
            # Identified by tax ID or address, but the printed name is not a known name of that vendor.
            return VendorMatch("ambiguous", None, basis, (vendor.vendor_id,),
                               f"the {' and '.join(basis)} match {vendor.vendor_id} but the printed name "
                               f"{name!r} is not one of its known names")
        conflicts = ()
        if len(tid) >= 6 and digits(vendor.tax_id) != tid:
            conflicts = (f"the printed tax ID {tax_id} differs from the vendor master",)
        return VendorMatch("found", vendor, basis, conflicts=conflicts)

    # ------------------------------------------------------------------- purchase orders and receipts

    def purchase_order(self, po_number: str | None, *, exclude_doc: str | None = None) -> PurchaseOrder | None:
        if not po_number:
            return None
        row = self.conn.execute("SELECT * FROM purchase_orders WHERE po_number = ?", (po_number.strip(),)).fetchone()
        if row is None:
            return None
        placeholders = ",".join("?" * len(CONSUMING_STATUSES))
        lines = []
        for ln in self.conn.execute("SELECT * FROM po_lines WHERE po_number = ? ORDER BY line_no", (row["po_number"],)):
            receipts = self.conn.execute(
                "SELECT quantity, je_id FROM goods_receipts WHERE po_number = ? AND line_no = ?",
                (row["po_number"], ln["line_no"])).fetchall()
            received = sum((Decimal(q) for q, _ in receipts), Decimal("0"))
            accrued = sum((Decimal(q) for q, je in receipts if je), Decimal("0"))
            invoiced = sum((Decimal(q) for (q,) in self.conn.execute(
                f"SELECT il.quantity FROM invoice_lines il JOIN invoices i USING (doc_id) "
                f"WHERE il.po_number = ? AND il.po_line = ? AND il.quantity IS NOT NULL AND i.doc_type = 'invoice' "
                f"AND i.status IN ({placeholders}) AND i.doc_id IS NOT ?",
                (row["po_number"], ln["line_no"], *CONSUMING_STATUSES, exclude_doc))), Decimal("0"))
            lines.append(POLine(ln["line_no"], ln["item_code"], ln["description"], Decimal(ln["quantity"]), ln["uom"],
                                Decimal(ln["unit_price"]), ln["account"], from_cents(ln["amount_cents"]),
                                received, invoiced, accrued))
        return PurchaseOrder(row["po_number"], row["vendor_id"], row["department"],
                             date.fromisoformat(row["order_date"]), row["freight_terms"], row["approved_by"],
                             row["status"], from_cents(row["total_cents"]), tuple(lines))

    def open_purchase_orders(self, vendor_id: str, *, exclude_doc: str | None = None) -> list[PurchaseOrder]:
        numbers = [r[0] for r in self.conn.execute(
            "SELECT po_number FROM purchase_orders WHERE vendor_id = ? AND status = 'open' ORDER BY po_number",
            (vendor_id,))]
        return [self.purchase_order(n, exclude_doc=exclude_doc) for n in numbers]

    # ------------------------------------------------------------------- contracts

    def contract(self, contract_id: str | None, *, exclude_doc: str | None = None) -> ContractRecord | None:
        if not contract_id:
            return None
        row = self.conn.execute("SELECT * FROM contracts WHERE contract_id = ?",
                                (contract_id.strip().upper(),)).fetchone()
        return self._contract(row, exclude_doc) if row else None

    def contracts_for_vendor(self, vendor_id: str, *, exclude_doc: str | None = None) -> list[ContractRecord]:
        return [self._contract(r, exclude_doc) for r in self.conn.execute(
            "SELECT * FROM contracts WHERE vendor_id = ? ORDER BY contract_id", (vendor_id,))]

    def _contract(self, row: sqlite3.Row, exclude_doc: str | None) -> ContractRecord:
        placeholders = ",".join("?" * len(CONSUMING_STATUSES))
        consumed = self.conn.execute(
            f"SELECT COALESCE(SUM(total_cents), 0) FROM invoices WHERE contract_id = ? AND status IN ({placeholders}) "
            f"AND doc_id IS NOT ?", (row["contract_id"], *CONSUMING_STATUSES, exclude_doc)).fetchone()[0]
        monthly = row["monthly_amount_cents"]
        return ContractRecord(row["contract_id"], row["vendor_id"], row["kind"], row["description"],
                              date.fromisoformat(row["start_date"]), date.fromisoformat(row["end_date"]),
                              row["billing"], from_cents(monthly) if monthly is not None else None,
                              from_cents(row["not_to_exceed_cents"]), row["department"], row["account"],
                              row["status"], from_cents(consumed))

    # ------------------------------------------------------------------- invoices already submitted

    def prior_invoices(self, vendor_id: str, *, exclude_doc: str | None = None) -> list[PriorInvoice]:
        placeholders = ",".join("?" * len(NOT_SUBMITTED_STATUSES))
        return [PriorInvoice(r["doc_id"], r["origin"], r["doc_type"], r["status"], r["invoice_number"],
                             r["normalized_number"], r["core_number"],
                             date.fromisoformat(r["invoice_date"]) if r["invoice_date"] else None,
                             from_cents(r["total_cents"]) if r["total_cents"] is not None else None, r["sha256"])
                for r in self.conn.execute(
                    f"SELECT * FROM invoices WHERE vendor_id = ? AND status NOT IN ({placeholders}) "
                    f"AND doc_id IS NOT ? {_BEFORE} ORDER BY doc_id",
                    (vendor_id, *NOT_SUBMITTED_STATUSES, exclude_doc, exclude_doc))]

    def unidentified_invoices(self, printed_name: str | None, *, exclude_doc: str | None = None) -> list[PriorInvoice]:
        """Submitted invoices whose vendor is not identified yet and whose printed vendor name is the same."""
        key = name_key(printed_name)
        if not key:
            return []
        placeholders = ",".join("?" * len(NOT_SUBMITTED_STATUSES))
        return [PriorInvoice(r["doc_id"], r["origin"], r["doc_type"], r["status"], r["invoice_number"],
                             r["normalized_number"], r["core_number"],
                             date.fromisoformat(r["invoice_date"]) if r["invoice_date"] else None,
                             from_cents(r["total_cents"]) if r["total_cents"] is not None else None, r["sha256"])
                for r in self.conn.execute(
                    f"SELECT * FROM invoices WHERE vendor_id IS NULL AND status NOT IN ({placeholders}) "
                    f"AND doc_id IS NOT ? {_BEFORE} ORDER BY doc_id",
                    (*NOT_SUBMITTED_STATUSES, exclude_doc, exclude_doc))
                if name_key(r["vendor_name_printed"]) == key]

    def same_file(self, sha256: str | None, *, exclude_doc: str | None = None) -> list[str]:
        if not sha256:
            return []
        placeholders = ",".join("?" * len(NOT_SUBMITTED_STATUSES))
        return [r[0] for r in self.conn.execute(
            f"SELECT doc_id FROM invoices WHERE sha256 = ? AND status NOT IN ({placeholders}) AND doc_id IS NOT ? "
            f"{_BEFORE} ORDER BY doc_id", (sha256, *NOT_SUBMITTED_STATUSES, exclude_doc, exclude_doc))]

    def invoice_by_number(self, vendor_id: str, normalized_number: str) -> list[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM invoices WHERE vendor_id = ? AND normalized_number = ? "
                                 "AND doc_type = 'invoice' ORDER BY doc_id", (vendor_id, normalized_number)).fetchall()

    # ------------------------------------------------------------------- organization

    def departments(self) -> dict[str, sqlite3.Row]:
        return {r["department"]: r for r in self.conn.execute("SELECT * FROM departments")}

    def department_for(self, printed: str | None) -> str | None:
        """A printed cost center or department ("CC-300", "CC-300 Legal", "Legal", "LEG") to a department code,
        only when exactly one department matches."""
        if not printed:
            return None
        text = printed.strip()
        upper = re.sub(r"\s+", "", text.upper())
        found = set()
        for code, row in self.departments().items():
            cc = row["cost_center"].upper()
            if re.search(rf"(?<![A-Z0-9]){re.escape(cc)}(?![0-9])", upper) or upper == code:
                found.add(code)
            elif name_key(row["name"]) and name_key(row["name"]) in name_key(text):
                found.add(code)
        return found.pop() if len(found) == 1 else None

    def accounts(self) -> dict[str, sqlite3.Row]:
        return {r["account"]: r for r in self.conn.execute("SELECT * FROM accounts")}

    def tax_rate(self, code: str) -> Decimal | None:
        row = self.conn.execute("SELECT rate FROM tax_jurisdictions WHERE code = ?", (code,)).fetchone()
        return Decimal(row[0]) if row else None

    def personas(self) -> dict[str, Persona]:
        return {r["role"]: Persona(r["role"], r["name"], r["title"],
                                   from_cents(r["approval_limit_cents"]) if r["approval_limit_cents"] is not None
                                   else None, tuple(p for p in r["permissions"].split(";") if p))
                for r in self.conn.execute("SELECT * FROM personas")}

    def approval_rules(self) -> list[ApprovalRule]:
        return [ApprovalRule(r["level"], r["role"], from_cents(r["min_cents"]),
                             from_cents(r["max_cents"]) if r["max_cents"] is not None else None, r["applies_to"],
                             r["note"])
                for r in self.conn.execute("SELECT * FROM approval_matrix ORDER BY applies_to, level")]
