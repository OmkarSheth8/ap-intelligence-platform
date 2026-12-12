"""Generate the synthetic company's master data and financial history (deterministic, seeded).

Writes CSV and JSON files to ``data/company`` (or the folder given): company profile, departments, chart of
accounts, vendors, tax jurisdictions, contracts, personas, the approval matrix, accounting periods, purchase
orders and their lines, goods receipts, historical AP invoices and their lines, payments, and every journal
entry from the opening balance sheet on 2026-01-01 to the demo date. Every journal entry balances; the
generator asserts the reconciliations it relies on, and ``validate_company_data.py`` re-checks the written
files independently.

Usage: python tools/generate_company_data.py [OUT_DIR]
"""

from __future__ import annotations

import calendar
import csv
import json
import random
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import synthetic_spec as spec  # noqa: E402

D = Decimal
CENT = D("0.01")
ZERO = D("0.00")
ROOT = Path(__file__).resolve().parents[1]


def q(value) -> Decimal:
    return D(value).quantize(CENT, rounding=ROUND_HALF_UP)


def month_end(month: int) -> date:
    return date(spec.FISCAL_YEAR, month, calendar.monthrange(spec.FISCAL_YEAR, month)[1])


class Money:
    """Random amounts as whole cents (never floats)."""

    def __init__(self, rng: random.Random) -> None:
        self.rng = rng

    def between(self, lo: str, hi: str) -> Decimal:
        return D(self.rng.randint(int(D(lo) * 100), int(D(hi) * 100))) / 100


# ------------------------------------------------------------------ book


@dataclass
class JournalLine:
    account: str
    department: str
    debit: Decimal
    credit: Decimal
    memo: str = ""


@dataclass
class JournalEntry:
    je_id: str
    entry_date: date
    description: str
    source: str            # opening | summary | ap_invoice | ap_payment | goods_receipt | tax_remittance
    reference: str
    lines: list[JournalLine]


class Book:
    def __init__(self) -> None:
        self.entries: list[JournalEntry] = []

    def post(self, entry_date: date, description: str, source: str, reference: str,
             lines: list[tuple[str, str, Decimal, Decimal, str]]) -> JournalEntry:
        jl = [JournalLine(a, d, q(dr), q(cr), m) for a, d, dr, cr, m in lines if q(dr) or q(cr)]
        debit = sum((x.debit for x in jl), ZERO)
        credit = sum((x.credit for x in jl), ZERO)
        if debit != credit or debit == ZERO or len(jl) < 2:
            raise AssertionError(f"unbalanced or empty entry {description}: {debit} vs {credit}")
        for x in jl:
            if x.debit and x.credit or x.debit < 0 or x.credit < 0:
                raise AssertionError(f"bad line in {description}: {x}")
        entry = JournalEntry("", entry_date, description, source, reference, jl)
        self.entries.append(entry)
        return entry

    def number(self) -> None:
        order = {"opening": 0, "goods_receipt": 1, "ap_invoice": 2, "summary": 3, "tax_remittance": 4,
                 "ap_payment": 5}
        self.entries.sort(key=lambda e: (e.entry_date, order[e.source], e.reference, e.description))
        for i, entry in enumerate(self.entries, start=1):
            entry.je_id = f"JE-2026-{i:06d}"

    def balance(self, account: str, until: date | None = None) -> Decimal:
        total = ZERO
        for e in self.entries:
            if until and e.entry_date > until:
                continue
            for x in e.lines:
                if x.account == account:
                    total += x.debit - x.credit
        return total


# --------------------------------------------------------------- records


@dataclass
class InvoiceLine:
    description: str
    account: str
    department: str
    amount: Decimal
    po_number: str = ""
    po_line: int | None = None
    quantity: Decimal | None = None
    unit_price: Decimal | None = None
    item_code: str = ""


@dataclass
class Invoice:
    doc_id: str
    vendor_id: str
    invoice_number: str
    invoice_date: date
    received_date: date
    lines: list[InvoiceLine]
    tax: Decimal = ZERO
    use_tax: Decimal = ZERO
    po_number: str = ""
    contract_id: str = ""
    description: str = ""
    period_note: str = ""
    payment_id: str = ""
    paid_date: date | None = None
    je_id: str = ""
    entry: JournalEntry | None = None

    @property
    def subtotal(self) -> Decimal:
        return sum((x.amount for x in self.lines), ZERO)

    @property
    def total(self) -> Decimal:
        return self.subtotal + self.tax

    @property
    def due_date(self) -> date:
        return self.invoice_date + timedelta(days=spec.VENDOR_BY_ID[self.vendor_id].terms_days)


@dataclass
class PurchaseOrder:
    po_number: str
    vendor_id: str
    department: str
    order_date: date
    freight_terms: str
    lines: list[spec.POLine]
    approved_by: str = "ap_manager"
    receipts: list[tuple[str, date, int, Decimal, str]] = field(default_factory=list)  # gr, date, line, qty, je


CATALOG = {
    "VND-0101": [("AH-310", "Aluminum sensor housing AH-310", D("14.20")),
                 ("AH-320", "Aluminum sensor housing, large AH-320", D("18.90")),
                 ("MB-44", "Stainless mounting bracket MB-44", D("6.75")),
                 ("GK-12", "Gasket kit GK-12", D("2.35")),
                 ("SP-08", "Sensor probe shaft SP-08", D("9.60"))],
    "VND-0102": [("HS-220", "Humidity sensor chip HS-220", D("3.80")),
                 ("TS-140", "Temperature sensor TS-140", D("2.95")),
                 ("PM-25", "Particulate sensor module PM-25", D("11.40")),
                 ("MCU-7", "Microcontroller MCU-7", D("4.65"))],
    "VND-0111": [("EN-75", "Polycarbonate enclosure EN-75", D("5.10")),
                 ("EN-90", "Polycarbonate enclosure EN-90", D("6.85")),
                 ("LW-3", "Optical lens window LW-3", D("1.95"))],
}


class Generator:
    def __init__(self) -> None:
        self.rng = random.Random(spec.SEED)
        self.money = Money(self.rng)
        self.book = Book()
        self.invoices: list[Invoice] = []
        self.opening_invoices: list[Invoice] = []
        self.pos: list[PurchaseOrder] = []
        self.payments: list[dict] = []
        self.doc_seq = 0
        self.po_seq = 0
        self.gr_seq = 0
        self.inv_seq: dict[str, int] = defaultdict(int)
        self.receipts_by_month: dict[int, Decimal] = defaultdict(lambda: ZERO)
        self.tax_rate = spec.TAX_JURISDICTIONS[0][2]

    # ------------------------------------------------------------ ids

    def doc_id(self) -> str:
        self.doc_seq += 1
        return f"DOC-{self.doc_seq:06d}"

    def number_for(self, vendor_id: str, start: int, step: tuple[int, int] = (7, 19)) -> str:
        vendor = spec.VENDOR_BY_ID[vendor_id]
        if not self.inv_seq[vendor_id]:
            self.inv_seq[vendor_id] = start
        else:
            self.inv_seq[vendor_id] += self.rng.randint(*step)
        return f"{vendor.invoice_prefix}{self.inv_seq[vendor_id]}"

    # ------------------------------------------------------ invoices

    def add_invoice(self, vendor_id: str, number: str, inv_date: date, lines: list[InvoiceLine], *,
                    tax: Decimal = ZERO, use_tax: Decimal = ZERO, po_number: str = "", contract_id: str = "",
                    description: str = "", opening: bool = False, received_delay: int = 2) -> Invoice:
        inv = Invoice(self.doc_id(), vendor_id, number, inv_date, inv_date + timedelta(days=received_delay),
                      lines, q(tax), q(use_tax), po_number, contract_id, description)
        (self.opening_invoices if opening else self.invoices).append(inv)
        if opening:
            return inv
        entry_lines: list[tuple[str, str, Decimal, Decimal, str]] = []
        for x in inv.lines:
            account = "2050" if x.po_number and x.account in ("1200", "1500") else x.account
            dept = "" if account.startswith(("1", "2")) else x.department
            entry_lines.append((account, dept, x.amount, ZERO, x.description[:60]))
        if inv.tax:
            # Vendor-charged sales tax is part of the cost of what was bought (the first line's account).
            first = inv.lines[0]
            account = first.account if not first.po_number else "5200"
            dept = "" if account.startswith(("1", "2")) else first.department
            entry_lines.append((account, dept, inv.tax, ZERO, "sales tax charged by vendor"))
        if inv.use_tax:
            first = inv.lines[0]
            entry_lines.append((first.account, "" if first.account.startswith("1") else first.department,
                                inv.use_tax, ZERO, "use tax accrued"))
            entry_lines.append(("2210", "", ZERO, inv.use_tax, "use tax accrued"))
        entry_lines.append(("2000", "", ZERO, inv.total, f"{vendor_id} {number}"))
        inv.entry = self.book.post(inv_date, f"AP invoice {number} ({spec.VENDOR_BY_ID[vendor_id].legal_name})",
                                   "ap_invoice", inv.doc_id, entry_lines)
        return inv

    def simple(self, vendor_id: str, number: str, inv_date: date, amount: Decimal, description: str, *,
               department: str | None = None, account: str | None = None, contract_id: str = "",
               taxable: bool = False) -> Invoice:
        vendor = spec.VENDOR_BY_ID[vendor_id]
        line = InvoiceLine(description, account or vendor.default_account, department or vendor.default_department,
                           q(amount))
        tax = q(line.amount * self.tax_rate) if taxable else ZERO
        return self.add_invoice(vendor_id, number, inv_date, [line], tax=tax, contract_id=contract_id,
                                description=description)

    # ---------------------------------------------------------- POs

    def new_po_number(self) -> str:
        # Purchase orders for other spend (outside this data set) take the numbers in between.
        self.po_seq += self.rng.randint(5, 6)
        return f"PO-2026-{self.po_seq:04d}"

    def new_gr_number(self) -> str:
        self.gr_seq += self.rng.randint(4, 5)
        return f"GR-2026-{self.gr_seq:04d}"

    def receive(self, po: PurchaseOrder, when: date, lines: list[tuple[int, Decimal]], gr: str | None = None) -> None:
        gr = gr or self.new_gr_number()
        entry_lines = []
        total = ZERO
        for line_no, qty in lines:
            pol = next(x for x in po.lines if x.line_no == line_no)
            value = q(qty * pol.unit_price)
            total += value
            entry_lines.append((pol.account, "", value, ZERO, f"{po.po_number} line {line_no} {pol.item_code}"))
        entry_lines.append(("2050", "", ZERO, total, f"{po.po_number} received"))
        self.book.post(when, f"Goods receipt {gr} for {po.po_number}", "goods_receipt", gr, entry_lines)
        for line_no, qty in lines:
            po.receipts.append((gr, when, line_no, qty, ""))
            pol = next(x for x in po.lines if x.line_no == line_no)
            if pol.account == "1200":
                self.receipts_by_month[when.month] += q(qty * pol.unit_price)

    def invoice_po(self, po: PurchaseOrder, inv_date: date, number: str, *, freight: Decimal = ZERO,
                   use_tax: bool = False) -> Invoice:
        lines = []
        for pol in po.lines:
            received = sum((qty for _, _, n, qty, _ in po.receipts if n == pol.line_no), D("0"))
            if received:
                lines.append(InvoiceLine(pol.description, pol.account, po.department, q(received * pol.unit_price),
                                         po.po_number, pol.line_no, received, pol.unit_price, pol.item_code))
        if freight:
            lines.append(InvoiceLine("Freight, prepaid and added", "5200", po.department, q(freight)))
        utax = q(sum((x.amount for x in lines if x.po_number), ZERO) * self.tax_rate) if use_tax else ZERO
        return self.add_invoice(po.vendor_id, number, inv_date, lines, use_tax=utax, po_number=po.po_number,
                                description=f"Goods on {po.po_number}")

    # -------------------------------------------------------- history

    def opening(self) -> None:
        o = self.opening_invoices
        add = self.add_invoice
        add("VND-0109", "TCS-23861", date(2025, 12, 31), [InvoiceLine("Cloud hosting, December 2025", "6250", "ITS",
            D("9450.00"))], opening=True)
        add("VND-0114", "SFS-5108", date(2025, 12, 31), [InvoiceLine("Janitorial and maintenance, December 2025",
            "6700", "FAC", D("6200.00"))], opening=True)
        add("VND-0120", "NDS-1880", date(2025, 12, 31), [InvoiceLine("Managed IT help desk, December 2025", "6250",
            "ITS", D("3400.00"))], opening=True)
        add("VND-0108", "SUC-771204", date(2025, 12, 20), [InvoiceLine("Electricity and water, November 2025",
            "6150", "FAC", D("8120.55"))], opening=True)
        add("VND-0101", "HAL-24102", date(2025, 12, 18), [InvoiceLine("Aluminum sensor housing AH-310", "1200",
            "OPS", D("21480.00"))], opening=True)
        add("VND-0102", "KES-87402", date(2025, 12, 10), [InvoiceLine("Humidity sensor chip HS-220", "1200", "OPS",
            D("14960.00"))], opening=True)
        add("VND-0111", "QIP-60955", date(2025, 12, 22), [InvoiceLine("Polycarbonate enclosure EN-75", "1200", "OPS",
            D("9880.00"))], opening=True)
        add("VND-0110", "MFL-40871", date(2025, 12, 28), [InvoiceLine("Inbound freight, December 2025", "5200",
            "OPS", D("1845.20"))], opening=True)
        add("VND-0104", "BV-2599", date(2025, 12, 31), [InvoiceLine("Legal services, December 2025", "6300", "LEG",
            D("5000.00"))], opening=True)
        ap = sum((i.total for i in o), ZERO)
        assets = [("1000", D("1850000.00")), ("1100", D("1240000.00")), ("1200", D("610000.00")),
                  ("1210", D("455000.00")), ("1300", D("24000.00")), ("1310", D("30000.00")),
                  ("1500", D("2400000.00")), ("1510", D("380000.00")), ("1600", D("520000.00"))]
        contra = [("1550", D("1140000.00"))]
        liabilities = [("2000", ap), ("2100", D("96000.00")), ("2150", D("214000.00")), ("2300", D("185000.00")),
                       ("2500", D("1500000.00")), ("3000", D("50000.00")), ("3100", D("2400000.00"))]
        debit_total = sum((a for _, a in assets), ZERO)
        credit_total = sum((a for _, a in contra + liabilities), ZERO)
        retained = debit_total - credit_total
        lines = [(a, "", v, ZERO, "opening balance") for a, v in assets]
        lines += [(a, "", ZERO, v, "opening balance") for a, v in contra + liabilities]
        lines.append(("3200", "", ZERO, retained, "opening balance"))
        self.book.post(date(2026, 1, 1), "Opening balance sheet", "opening", "OPENING-2026", lines)

    def recurring(self) -> None:
        m = self.money
        for month in range(1, 13):
            first = date(2026, month, 1)
            name = first.strftime("%B %Y")
            self.simple("VND-0107", f"CRP-{2026}{month:02d}", first, D("28500.00"), f"Facility rent, {name}",
                        contract_id="CTR-2024-011")
            if month == 12:
                continue
            end = month_end(month)
            self.simple("VND-0109", self.number_for("VND-0109", 23905), end, m.between("8000", "11500"),
                        f"Cloud hosting and data platform, {name}", contract_id="CTR-2026-003")
            self.simple("VND-0114", self.number_for("VND-0114", 5121), end, D("6200.00"),
                        f"Janitorial and building maintenance, {name}", contract_id="CTR-2026-005")
            self.simple("VND-0120", self.number_for("VND-0120", 1893), end, D("3400.00"),
                        f"Managed IT help desk, {name}", contract_id="CTR-2026-006")
            self.simple("VND-0108", self.number_for("VND-0108", 771390, (150, 260)), date(2026, month, 20),
                        m.between("7000", "9500"), f"Electricity and water, {name}")
            self.simple("VND-0117", self.number_for("VND-0117", 3305), date(2026, month, 5),
                        m.between("2000", "6000"), f"Corporate travel, {name}",
                        department="SAL" if month % 2 else "EXE")
            self.simple("VND-0110", self.number_for("VND-0110", 40915), date(2026, month, 15),
                        m.between("1200", "2800"), f"Inbound freight, {name}")
            if month <= 10:   # the November invoice is sample invoice 2
                self.simple("VND-0104", f"BV-{2599 + month}", date(2026, month, 28),
                            D("5000.00"), f"Outside general counsel, {name} (flat fee)",
                            contract_id="ENG-2026-004")
            # Lab supplies: one or two invoices a month.
            for day in (6, 19)[: 1 + (month % 2)]:
                self.simple("VND-0106", self.number_for("VND-0106", 30102, (9, 17)), date(2026, month, day),
                            m.between("400", "3000"), "Laboratory consumables", taxable=True)
        # Office supplies: twice a month; the 9 October invoice is the one sample invoice 3 resubmits.
        index = 0
        for month in range(1, 12):
            for day in (9, 23):
                inv_date = date(2026, month, day)
                dept = ("FIN", "EXE", "HRS", "SAL")[index % 4]
                if inv_date == spec.DUPLICATE_SOURCE["invoice_date"]:
                    src = spec.DUPLICATE_SOURCE
                    lines = [InvoiceLine(desc, "6600", src["department"], q(qty * price), quantity=qty,
                                         unit_price=price, item_code=code)
                             for code, desc, qty, _, price in src["lines"]]
                    subtotal = sum((x.amount for x in lines), ZERO)
                    self.add_invoice("VND-0103", src["invoice_number"], inv_date, lines,
                                     tax=q(subtotal * self.tax_rate), description="Office supplies")
                else:
                    number = 10250 + 11 * index if index < 18 else 10458 + 11 * (index - 18)
                    self.simple("VND-0103", f"NOS-{number}", inv_date, m.between("250", "1600"), "Office supplies",
                                department=dept, taxable=True)
                index += 1
        # Audit and reviews (ENG-2026-002), marketing, insurance.
        for when, amount, text in ((date(2026, 2, 20), "24000.00", "Audit planning and interim procedures"),
                                   (date(2026, 3, 27), "28000.00", "Year-end audit fieldwork"),
                                   (date(2026, 5, 15), "2800.00", "First-quarter review"),
                                   (date(2026, 8, 14), "2900.00", "Second-quarter review"),
                                   (date(2026, 11, 13), "3000.00", "Third-quarter review")):
            self.simple("VND-0112", self.number_for("VND-0112", 26011, (3, 9)), when, D(amount), text,
                        contract_id="ENG-2026-002")
        for when, amount, text in ((date(2026, 3, 31), "14500.00", "Spring product campaign"),
                                   (date(2026, 6, 30), "16200.00", "Trade show booth and collateral"),
                                   (date(2026, 9, 30), "12800.00", "Autumn digital campaign"),
                                   (date(2026, 11, 13), "9600.00", "Customer conference sponsorship")):
            self.simple("VND-0113", self.number_for("VND-0113", 711, (4, 11)), when, D(amount), text)
        self.simple("VND-0115", "BIB-2026-0712", date(2026, 7, 1), D("48000.00"),
                    "Commercial insurance program, July 2026 to June 2027 (annual premium)", account="1300")

    def inventory(self) -> None:
        plan = [("VND-0101", 2), ("VND-0102", 2), ("VND-0111", 1)]
        orders: list[tuple] = [(date(2026, month, 3 + 11 * k), vendor_id, None)
                               for month in range(1, 12) for vendor_id, count in plan for k in range(count)]
        # Lab equipment (capitalized; the out-of-state vendor charges no tax, so use tax is accrued).
        orders.append((date(2026, 2, 20), "VND-0116", (date(2026, 3, 10), date(2026, 3, 12),
                                                       "Environmental test chamber ETC-900", D("42000.00"),
                                                       "CTE-5520")))
        orders.append((date(2026, 11, 2), "VND-0116", (date(2026, 11, 24), date(2026, 11, 25),
                                                       "Salt-fog corrosion test cabinet SF-200", D("18400.00"),
                                                       "CTE-5874")))
        orders.sort(key=lambda o: (o[0], o[1]))       # numbers follow the order dates
        first_open = min(p.po_number for p in spec.OPEN_POS)
        for order, vendor_id, equipment in orders:
            po_number = self.new_po_number()
            assert po_number < first_open, f"{po_number} would collide with the demo purchase orders"
            if equipment:
                received, inv_date, desc, price, number = equipment
                po = PurchaseOrder(po_number, vendor_id, "ENG", order, "included",
                                   [spec.POLine(1, desc.split()[-1], desc, D("1"), "EA", price, "1500")])
                self.pos.append(po)
                self.receive(po, received, [(1, D("1"))])
                self.invoice_po(po, inv_date, number, use_tax=True)
                continue
            items = self.rng.sample(CATALOG[vendor_id], k=self.rng.randint(1, 3))
            lines = [spec.POLine(i, code, desc, D(self.rng.randrange(4000, 20001, 200)), "EA", price, "1200")
                     for i, (code, desc, price) in enumerate(items, start=1)]
            freight_terms = "prepay_and_add" if vendor_id == "VND-0101" else "included"
            po = PurchaseOrder(po_number, vendor_id, "OPS", order, freight_terms, lines)
            self.pos.append(po)
            received = order + timedelta(days=self.rng.randint(7, 12))
            self.receive(po, received, [(x.line_no, x.quantity) for x in lines])
            inv_date = received + timedelta(days=self.rng.randint(1, 3))
            freight = self.money.between("45", "140") if freight_terms == "prepay_and_add" else ZERO
            start = {"VND-0101": 24110, "VND-0102": 87415, "VND-0111": 60961}[vendor_id]
            self.invoice_po(po, inv_date, self.number_for(vendor_id, start, (5, 13)), freight=freight)
        # The open purchase orders of the demo scenarios: received in December, not yet invoiced.
        for open_po in spec.OPEN_POS:
            po = PurchaseOrder(open_po.po_number, open_po.vendor_id, open_po.department, open_po.order_date,
                               open_po.freight_terms, list(open_po.lines), open_po.approved_by)
            self.pos.append(po)
            by_gr: dict[str, list] = defaultdict(list)
            for gr, when, line_no, qty in open_po.receipts:
                by_gr[(gr, when)].append((line_no, qty))
            for (gr, when), items in by_gr.items():
                self.receive(po, when, items, gr=gr)

    def summaries(self) -> None:
        m = self.money
        previous_revenue = None
        debt = D("1500000.00")
        for month in range(1, 12):
            end = month_end(month)
            name = end.strftime("%B %Y")
            revenue = m.between("2600000", "2900000")
            product = q(revenue * m.between("0.88", "0.92"))
            self.book.post(end, f"Revenue summary, {name}", "summary", f"REV-{month:02d}",
                           [("1100", "", revenue, ZERO, "invoiced sales"), ("4000", "", ZERO, product, "products"),
                            ("4100", "", ZERO, revenue - product, "services")])
            collected = (D("1240000.00") if month == 1 else q(previous_revenue * D("0.3"))) + q(revenue * D("0.7"))
            self.book.post(end, f"Customer collections, {name}", "summary", f"COL-{month:02d}",
                           [("1000", "", collected, ZERO, "collections"), ("1100", "", ZERO, collected, "collections")])
            previous_revenue = revenue
            payroll = {"EXE": "95000", "FIN": "118000", "LEG": "42000", "ENG": "410000", "SAL": "265000",
                       "ITS": "120000", "FAC": "48000", "HRS": "61000"}
            lines = [("5000", "OPS", m.between("360000", "390000"), ZERO, "manufacturing labor")]
            lines += [("6000", dept, D(base) + m.between("-2500", "2500"), ZERO, "salaries and benefits")
                      for dept, base in payroll.items()]
            total = sum((x[2] for x in lines), ZERO)
            lines.append(("1000", "", ZERO, total, "payroll funding"))
            self.book.post(end, f"Payroll summary, {name}", "summary", f"PAY-{month:02d}", lines)
            consumed = q(self.receipts_by_month[month] * D("0.98"))
            if consumed:
                self.book.post(end, f"Materials consumed in production, {name}", "summary", f"MAT-{month:02d}",
                               [("5000", "OPS", consumed, ZERO, "materials"), ("1200", "", ZERO, consumed, "materials")])
            self.book.post(end, f"Depreciation, {name}", "summary", f"DEP-{month:02d}",
                           [("6800", "OPS", D("24000.00"), ZERO, ""), ("6800", "ENG", D("9500.00"), ZERO, ""),
                            ("6800", "ITS", D("5000.00"), ZERO, ""), ("1550", "", ZERO, D("38500.00"), "")])
            self.book.post(end, f"Insurance expense (prepaid amortization), {name}", "summary", f"INS-{month:02d}",
                           [("6750", "FIN", D("4000.00"), ZERO, ""), ("1300", "", ZERO, D("4000.00"), "")])
            self.book.post(end, f"Software subscription expense (prepaid amortization), {name}", "summary",
                           f"SWA-{month:02d}",
                           [("6200", "ITS", D("2500.00"), ZERO, "CTR-2025-019"), ("1310", "", ZERO, D("2500.00"), "")])
            interest = q(debt * D("0.05") / 12)
            self.book.post(end, f"Interest on long-term debt, {name}", "summary", f"INT-{month:02d}",
                           [("7000", "FIN", interest, ZERO, ""), ("1000", "", ZERO, interest, "")])
            earned = m.between("2000", "4500")
            self.book.post(end, f"Interest income, {name}", "summary", f"INI-{month:02d}",
                           [("1000", "", earned, ZERO, ""), ("7100", "", ZERO, earned, "")])
            fees = m.between("350", "600")
            self.book.post(end, f"Bank fees, {name}", "summary", f"BNK-{month:02d}",
                           [("6900", "FIN", fees, ZERO, ""), ("1000", "", ZERO, fees, "")])
            if month in (3, 6, 9):
                self.book.post(end, f"Long-term debt principal payment, {name}", "summary", f"DBT-{month:02d}",
                               [("2500", "", D("75000.00"), ZERO, ""), ("1000", "", ZERO, D("75000.00"), "")])
                debt -= D("75000.00")
        # Use tax on the March equipment purchase, remitted with the April return.
        march = next(i for i in self.invoices if i.invoice_number == "CTE-5520")
        self.book.post(date(2026, 4, 20), "Use tax return, first quarter", "tax_remittance", "USE-TAX-Q1",
                       [("2210", "", march.use_tax, ZERO, ""), ("1000", "", ZERO, march.use_tax, "")])

    def pay(self) -> None:
        """Weekly payment runs on Fridays: an invoice is paid in the first run on or after three days before
        its due date, if that run is before the demo date."""
        runs: dict[tuple[date, str], list[Invoice]] = defaultdict(list)
        for inv in self.opening_invoices + self.invoices:
            target = inv.due_date - timedelta(days=3)
            run = target + timedelta(days=(4 - target.weekday()) % 7)
            if run < date(2026, 1, 2):
                run = date(2026, 1, 2)
            if run < spec.AS_OF:
                runs[(run, inv.vendor_id)].append(inv)
        seq = 0
        for (run, vendor_id), items in sorted(runs.items()):
            seq += 1
            pid = f"PAY-2026-{seq:04d}"
            amount = sum((i.total for i in items), ZERO)
            vendor = spec.VENDOR_BY_ID[vendor_id]
            entry = self.book.post(run, f"Payment {pid} to {vendor.legal_name}", "ap_payment", pid,
                                   [("2000", "", amount, ZERO, ", ".join(i.invoice_number for i in items)),
                                    ("1000", "", ZERO, amount, f"ACH to account ending {vendor.bank_last4}")])
            for inv in items:
                inv.payment_id, inv.paid_date = pid, run
            self.payments.append({"payment_id": pid, "payment_date": run, "vendor_id": vendor_id,
                                  "amount": amount, "method": "ACH", "bank_last4": vendor.bank_last4,
                                  "doc_ids": ";".join(i.doc_id for i in items), "entry": entry})

    # --------------------------------------------------------- checks

    def check(self) -> dict:
        book = self.book
        open_ap = sum((i.total for i in self.opening_invoices + self.invoices if not i.payment_id), ZERO)
        ap_control = -book.balance("2000")
        assert ap_control == open_ap, (ap_control, open_ap)
        grni = ZERO
        for po in self.pos:
            for pol in po.lines:
                received = sum((qty for _, _, n, qty, _ in po.receipts if n == pol.line_no), D("0"))
                invoiced = sum((x.quantity or 0 for i in self.invoices for x in i.lines
                                if x.po_number == po.po_number and x.po_line == pol.line_no), D("0"))
                assert invoiced <= received <= pol.quantity, (po.po_number, pol.line_no)
                grni += q((received - invoiced) * pol.unit_price)
        assert -book.balance("2050") == grni, (book.balance("2050"), grni)
        # Cash never negative at any date.
        cash = ZERO
        for e in sorted(book.entries, key=lambda e: e.entry_date):
            for x in e.lines:
                if x.account == "1000":
                    cash += x.debit - x.credit
            assert cash >= 0, (e.entry_date, cash)
        return {"open_ap": str(open_ap), "grni": str(grni), "cash": str(cash)}


# ------------------------------------------------------------------ write


def _write_csv(path: Path, header: list[str], rows: list[list]) -> None:
    import io

    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(header)
    for row in rows:
        writer.writerow(["" if v is None else (v.isoformat() if isinstance(v, date) else str(v)) for v in row])
    path.write_bytes(buffer.getvalue().encode("utf-8"))


def _period_status(month: int) -> str:
    return "closed" if month <= 10 else "open"


def write(gen: Generator, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    gen.book.number()
    company = dict(spec.COMPANY)
    (out / "company.json").write_bytes((json.dumps(company, indent=2) + "\n").encode("utf-8"))
    _write_csv(out / "departments.csv", ["department", "name", "cost_center", "head"],
               [list(d) for d in spec.DEPARTMENTS])
    _write_csv(out / "chart_of_accounts.csv", ["account", "name", "type", "subtype", "normal_balance", "flags"],
               [list(a) for a in spec.ACCOUNTS])
    _write_csv(out / "vendors.csv",
               ["vendor_id", "legal_name", "aliases", "tax_id", "status", "category", "default_account",
                "default_department", "terms_days", "terms_text", "po_required", "remit_lines", "bank_last4", "email",
                "risk", "is_1099", "taxable_goods", "collects_tax", "tax_exempt_purchase", "invoice_prefix"],
               [[v.vendor_id, v.legal_name, ";".join(v.aliases), v.tax_id, v.status, v.category, v.default_account,
                 v.default_department, v.terms_days, v.terms_text, v.po_required, " | ".join(v.remit_lines),
                 v.bank_last4, v.email, v.risk, v.is_1099, v.taxable_goods, v.collects_tax, v.tax_exempt_purchase,
                 v.invoice_prefix] for v in spec.VENDORS])
    _write_csv(out / "tax_jurisdictions.csv", ["code", "name", "rate", "note"],
               [list(t) for t in spec.TAX_JURISDICTIONS])
    _write_csv(out / "contracts.csv",
               ["contract_id", "vendor_id", "kind", "description", "start_date", "end_date", "billing",
                "monthly_amount", "not_to_exceed", "department", "account", "status"],
               [[c.contract_id, c.vendor_id, c.kind, c.description, c.start, c.end, c.billing, c.monthly_amount,
                 c.not_to_exceed, c.department, c.account, c.status] for c in spec.CONTRACTS])
    _write_csv(out / "personas.csv", ["role", "name", "title", "approval_limit", "permissions"],
               [list(p) for p in spec.PERSONAS])
    _write_csv(out / "approval_matrix.csv", ["level", "role", "min_amount", "max_amount", "applies_to", "note"],
               [list(a) for a in spec.APPROVAL_MATRIX])
    _write_csv(out / "periods.csv", ["period", "start_date", "end_date", "status"],
               [[f"2026-{m:02d}", date(2026, m, 1), month_end(m), _period_status(m)] for m in range(1, 13)])
    _write_csv(out / "purchase_orders.csv",
               ["po_number", "vendor_id", "department", "order_date", "freight_terms", "approved_by", "status",
                "total"],
               [[p.po_number, p.vendor_id, p.department, p.order_date, p.freight_terms, p.approved_by,
                 _po_status(gen, p), sum((q(x.quantity * x.unit_price) for x in p.lines), ZERO)]
                for p in sorted(gen.pos, key=lambda p: p.po_number)])
    _write_csv(out / "po_lines.csv",
               ["po_number", "line_no", "item_code", "description", "quantity", "uom", "unit_price", "account",
                "amount"],
               [[p.po_number, x.line_no, x.item_code, x.description, x.quantity, x.uom, x.unit_price, x.account,
                 q(x.quantity * x.unit_price)] for p in sorted(gen.pos, key=lambda p: p.po_number) for x in p.lines])
    gr_entries = {e.reference: e.je_id for e in gen.book.entries if e.source == "goods_receipt"}
    _write_csv(out / "goods_receipts.csv",
               ["gr_number", "po_number", "line_no", "receipt_date", "quantity", "amount", "je_id"],
               [[gr, p.po_number, n, when, qty, q(qty * next(x for x in p.lines if x.line_no == n).unit_price),
                 gr_entries[gr]] for p in sorted(gen.pos, key=lambda p: p.po_number)
                for gr, when, n, qty, _ in p.receipts])
    invoices = sorted(gen.opening_invoices + gen.invoices, key=lambda i: (i.invoice_date, i.doc_id))
    _write_csv(out / "ap_invoices.csv",
               ["doc_id", "vendor_id", "invoice_number", "invoice_date", "received_date", "due_date", "po_number",
                "contract_id", "description", "subtotal", "tax", "use_tax", "total", "status", "je_id",
                "payment_id", "paid_date", "opening"],
               [[i.doc_id, i.vendor_id, i.invoice_number, i.invoice_date, i.received_date, i.due_date, i.po_number,
                 i.contract_id, i.description or i.lines[0].description, i.subtotal, i.tax, i.use_tax, i.total,
                 "paid" if i.payment_id else "open", i.entry.je_id if i.entry else "", i.payment_id, i.paid_date,
                 i in gen.opening_invoices] for i in invoices])
    _write_csv(out / "ap_invoice_lines.csv",
               ["doc_id", "line_no", "description", "item_code", "quantity", "unit_price", "amount", "account",
                "department", "po_number", "po_line"],
               [[i.doc_id, n, x.description, x.item_code, x.quantity, x.unit_price, x.amount, x.account, x.department,
                 x.po_number, x.po_line] for i in invoices for n, x in enumerate(i.lines, start=1)])
    _write_csv(out / "payments.csv",
               ["payment_id", "payment_date", "vendor_id", "amount", "method", "bank_last4", "doc_ids", "je_id"],
               [[p["payment_id"], p["payment_date"], p["vendor_id"], p["amount"], p["method"], p["bank_last4"],
                 p["doc_ids"], p["entry"].je_id] for p in gen.payments])
    _write_csv(out / "journal_entries.csv", ["je_id", "entry_date", "period", "source", "reference", "description"],
               [[e.je_id, e.entry_date, e.entry_date.strftime("%Y-%m"), e.source, e.reference, e.description]
                for e in gen.book.entries])
    _write_csv(out / "journal_lines.csv", ["je_id", "line_no", "account", "department", "debit", "credit", "memo"],
               [[e.je_id, n, x.account, x.department, x.debit, x.credit, x.memo]
                for e in gen.book.entries for n, x in enumerate(e.lines, start=1)])


def _po_status(gen: Generator, po: PurchaseOrder) -> str:
    for pol in po.lines:
        invoiced = sum((x.quantity or 0 for i in gen.invoices for x in i.lines
                        if x.po_number == po.po_number and x.po_line == pol.line_no), D("0"))
        if invoiced < pol.quantity:
            return "open"
    return "closed"


def main(argv: list[str]) -> int:
    out = Path(argv[1]) if len(argv) > 1 else ROOT / "data" / "company"
    gen = Generator()
    gen.opening()
    gen.recurring()
    gen.inventory()
    gen.summaries()
    gen.pay()
    facts = gen.check()
    write(gen, out)
    print(f"wrote {out}: {len(gen.book.entries)} journal entries, {len(gen.invoices) + len(gen.opening_invoices)} "
          f"AP invoices, {len(gen.pos)} purchase orders, {len(gen.payments)} payments; open AP {facts['open_ap']}, "
          f"GRNI {facts['grni']}, cash {facts['cash']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
