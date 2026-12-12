"""The synthetic company: every name, number and scenario of the demo data set, in one place.

All of it is invented. "Corvane Instruments, Inc." and every vendor, person, address and identifier below are
fictional; any resemblance to real organizations or people is coincidental. Tax IDs use the prefix "00",
which is never issued, and e-mail domains end in ".example" (reserved, RFC 2606). Tax rates are demo rates,
not real ones.

Used by the development tools only (``generate_company_data.py``, ``generate_sample_invoices.py``). The
application never imports this module: it reads the generated files in ``data/company``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

D = Decimal

AS_OF = date(2026, 12, 15)
FISCAL_YEAR = 2026
SEED = 20261215

COMPANY = {
    "name": "Corvane Instruments, Inc.",
    "short_name": "Corvane",
    "industry": "Environmental-monitoring sensors and instruments (design and manufacturing)",
    "employees": 350,
    "fiscal_year": FISCAL_YEAR,
    "fiscal_year_start": "2026-01-01",
    "currency": "USD",
    "as_of": AS_OF.isoformat(),
    "address_lines": ["2200 Larkspur Ridge Parkway, Suite 400", "Alder Falls, CO 80599"],
    "ap_email": "ap@corvane.example",
    "home_jurisdiction": "ALF",
    "disclaimer": ("Corvane Instruments, Inc. and every vendor, person, address and number in this data set are "
                   "fictional and generated for demonstration. Any resemblance to real organizations or people "
                   "is coincidental. Tax rates are demo rates. No real financial transactions occur."),
}

# code, name, cost center, head (persona name)
DEPARTMENTS = [
    ("EXE", "Executive", "CC-100", "Thomas Reyes"),
    ("FIN", "Finance & Accounting", "CC-200", "Elena Brooks"),
    ("LEG", "Legal", "CC-300", "Marcus Hale"),
    ("ENG", "Engineering & R&D", "CC-400", "Lena Ortiz"),
    ("OPS", "Manufacturing Operations", "CC-500", "Samuel Okafor"),
    ("SAL", "Sales & Marketing", "CC-600", "Nadia Brennan"),
    ("ITS", "Information Technology", "CC-700", "Ravi Menon"),
    ("FAC", "Facilities", "CC-800", "Owen Castillo"),
    ("HRS", "Human Resources", "CC-900", "Hana Sato"),
]

# account, name, type, subtype, normal balance, flags
ACCOUNTS = [
    ("1000", "Cash - Operating", "asset", "current_asset", "debit", ""),
    ("1100", "Accounts Receivable", "asset", "current_asset", "debit", ""),
    ("1200", "Inventory - Raw Materials", "asset", "current_asset", "debit", ""),
    ("1210", "Inventory - Finished Goods", "asset", "current_asset", "debit", ""),
    ("1300", "Prepaid Expenses", "asset", "current_asset", "debit", ""),
    ("1310", "Prepaid Software", "asset", "current_asset", "debit", ""),
    ("1500", "Machinery & Lab Equipment", "asset", "fixed_asset", "debit", ""),
    ("1510", "Computer Equipment", "asset", "fixed_asset", "debit", ""),
    ("1550", "Accumulated Depreciation", "asset", "contra_asset", "credit", ""),
    ("1600", "Leasehold Improvements", "asset", "fixed_asset", "debit", ""),
    ("2000", "Accounts Payable", "liability", "current_liability", "credit", "control:ap"),
    ("2050", "Goods Received Not Invoiced", "liability", "current_liability", "credit", "control:grni"),
    ("2100", "Accrued Expenses", "liability", "current_liability", "credit", ""),
    ("2150", "Accrued Payroll", "liability", "current_liability", "credit", ""),
    ("2210", "Use Tax Payable", "liability", "current_liability", "credit", ""),
    ("2300", "Deferred Revenue", "liability", "current_liability", "credit", ""),
    ("2500", "Long-Term Debt", "liability", "long_term_liability", "credit", ""),
    ("3000", "Common Stock", "equity", "equity", "credit", ""),
    ("3100", "Additional Paid-In Capital", "equity", "equity", "credit", ""),
    ("3200", "Retained Earnings", "equity", "equity", "credit", ""),
    ("4000", "Product Revenue", "revenue", "revenue", "credit", ""),
    ("4100", "Service Revenue", "revenue", "revenue", "credit", ""),
    ("5000", "Cost of Goods Sold", "expense", "cost_of_sales", "debit", ""),
    ("5100", "Purchase Price Variance", "expense", "cost_of_sales", "debit", ""),
    ("5200", "Freight-In", "expense", "cost_of_sales", "debit", ""),
    ("6000", "Salaries & Wages", "expense", "operating_expense", "debit", ""),
    ("6100", "Rent", "expense", "operating_expense", "debit", ""),
    ("6150", "Utilities", "expense", "operating_expense", "debit", ""),
    ("6200", "Software Subscriptions", "expense", "operating_expense", "debit", ""),
    ("6250", "IT Services & Hosting", "expense", "operating_expense", "debit", ""),
    ("6300", "Legal Fees", "expense", "operating_expense", "debit", ""),
    ("6310", "Audit & Accounting Fees", "expense", "operating_expense", "debit", ""),
    ("6320", "Consulting Fees", "expense", "operating_expense", "debit", ""),
    ("6400", "Marketing & Advertising", "expense", "operating_expense", "debit", ""),
    ("6500", "Travel", "expense", "operating_expense", "debit", ""),
    ("6600", "Office Supplies", "expense", "operating_expense", "debit", ""),
    ("6650", "Lab Supplies", "expense", "operating_expense", "debit", ""),
    ("6700", "Repairs & Maintenance", "expense", "operating_expense", "debit", ""),
    ("6750", "Insurance", "expense", "operating_expense", "debit", ""),
    ("6800", "Depreciation", "expense", "operating_expense", "debit", ""),
    ("6900", "Bank Fees", "expense", "operating_expense", "debit", ""),
    ("6950", "Calibration & Testing Services", "expense", "operating_expense", "debit", ""),
    ("7000", "Interest Expense", "expense", "other_expense", "debit", ""),
    ("7100", "Interest Income", "revenue", "other_income", "credit", ""),
]


@dataclass(frozen=True)
class Vendor:
    vendor_id: str
    legal_name: str
    aliases: tuple[str, ...]
    tax_id: str
    status: str                     # active | inactive | blocked
    category: str                   # inventory | professional_services | software | facilities | utilities | ...
    default_account: str
    default_department: str
    terms_days: int
    terms_text: str
    po_required: bool
    remit_lines: tuple[str, ...]
    bank_last4: str
    email: str
    risk: str                       # low | medium | high
    is_1099: bool
    taxable_goods: bool             # sells goods that are subject to sales/use tax (unless exempt)
    collects_tax: bool              # charges sales tax on its invoices
    tax_exempt_purchase: bool       # purchases are exempt (manufacturing inputs, certificate on file)
    invoice_prefix: str


V = Vendor
VENDORS = [
    V("VND-0101", "Halvorsen Precision Components, Inc.", ("Halvorsen Precision", "Halvorsen Precision Components"),
      "00-3184427", "active", "inventory", "1200", "OPS", 30, "Net 30", True,
      ("Halvorsen Precision Components, Inc.", "PO Box 4471", "Kettle Bend, MN 55998"), "4416",
      "billing@halvorsen-precision.example", "low", False, True, True, True, "HAL-"),
    V("VND-0102", "Keswick Electronics Supply LLC", ("Keswick Electronics", "Keswick Electronics Supply"),
      "00-5520913", "active", "inventory", "1200", "OPS", 45, "Net 45", True,
      ("Keswick Electronics Supply LLC", "880 Foundry Lane", "Marrow Creek, OR 97899"), "6032",
      "ar@keswick-electronics.example", "low", False, True, False, True, "KES-"),
    V("VND-0103", "Northgate Office Supply Co.", ("Northgate Office Supply", "Northgate Office"),
      "00-2276510", "active", "office_supplies", "6600", "FIN", 30, "Net 30", False,
      ("Northgate Office Supply Co.", "14 Commerce Row", "Alder Falls, CO 80599"), "1187",
      "invoices@northgate-office.example", "low", False, True, True, False, "NOS-"),
    V("VND-0104", "Brightwater & Vance LLP", ("Brightwater and Vance", "Brightwater & Vance"),
      "00-7714032", "active", "professional_services", "6300", "LEG", 30, "Net 30", False,
      ("Brightwater & Vance LLP", "500 Granite Plaza, 12th Floor", "Denholm, CO 80598"), "5521",
      "billing@brightwater-vance.example", "low", True, False, False, False, "BV-"),
    V("VND-0105", "Lumenstack Analytics, Inc.", ("Lumenstack", "Lumenstack Analytics"),
      "00-9043318", "active", "software", "6200", "ITS", 30, "Net 30", False,
      ("Lumenstack Analytics, Inc.", "77 Meridian Court", "Solace Bay, WA 98999"), "2290",
      "accounts@lumenstack.example", "medium", False, False, False, False, "LSA-"),
    V("VND-0106", "Ostrava Lab Supply Co.", ("Ostrava Lab Supply", "Ostrava Laboratory Supply"),
      "00-6631205", "active", "lab_supplies", "6650", "ENG", 30, "Net 30", False,
      ("Ostrava Lab Supply Co.", "3020 Beacon Mill Road", "Alder Falls, CO 80599"), "7790",
      "orders@ostrava-lab.example", "low", False, True, True, False, "OLS-"),
    V("VND-0107", "Cascade Ridge Properties LLC", ("Cascade Ridge Properties",),
      "00-1148876", "active", "facilities", "6100", "FAC", 10, "Net 10", False,
      ("Cascade Ridge Properties LLC", "1900 Summit Tower Road", "Alder Falls, CO 80599"), "3304",
      "rent@cascade-ridge.example", "low", False, False, False, False, "CRP-"),
    V("VND-0108", "Silverbend Utilities Cooperative", ("Silverbend Utilities",),
      "00-4402981", "active", "utilities", "6150", "FAC", 20, "Net 20", False,
      ("Silverbend Utilities Cooperative", "PO Box 900", "Alder Falls, CO 80599"), "8812",
      "billing@silverbend-coop.example", "low", False, False, False, False, "SUC-"),
    V("VND-0109", "Tessaract Cloud Services, Inc.", ("Tessaract Cloud", "Tessaract"),
      "00-8820147", "active", "it_services", "6250", "ITS", 30, "Net 30", False,
      ("Tessaract Cloud Services, Inc.", "400 Lattice Way", "Port Ellery, CA 94999"), "9145",
      "billing@tessaract-cloud.example", "low", False, False, False, False, "TCS-"),
    V("VND-0110", "Marlowe Freight Lines, Inc.", ("Marlowe Freight",),
      "00-3359904", "active", "freight", "5200", "OPS", 15, "Net 15", False,
      ("Marlowe Freight Lines, Inc.", "61 Depot Street", "Hollins Ford, NE 68999"), "2468",
      "freightbills@marlowe-freight.example", "low", False, False, False, False, "MFL-"),
    V("VND-0111", "Quillon Industrial Plastics Corp.", ("Quillon Industrial Plastics", "Quillon Plastics"),
      "00-7265518", "active", "inventory", "1200", "OPS", 30, "Net 30", True,
      ("Quillon Industrial Plastics Corp.", "2 Resin Works Drive", "Larch Hollow, OH 45999"), "5576",
      "receivables@quillon-plastics.example", "low", False, True, False, True, "QIP-"),
    V("VND-0112", "Arden & Pike CPAs LLP", ("Arden and Pike", "Arden & Pike"),
      "00-1630459", "active", "professional_services", "6310", "FIN", 30, "Net 30", False,
      ("Arden & Pike CPAs LLP", "88 Ledger Square", "Denholm, CO 80598"), "6610",
      "billing@ardenpike.example", "low", True, False, False, False, "APC-"),
    V("VND-0113", "Harbinger Marketing Studio LLC", ("Harbinger Marketing",),
      "00-2908163", "active", "marketing", "6400", "SAL", 30, "Net 30", False,
      ("Harbinger Marketing Studio LLC", "15 Signal Street", "Alder Falls, CO 80599"), "4073",
      "studio@harbinger-marketing.example", "medium", True, False, False, False, "HMS-"),
    V("VND-0114", "Sorrel Facilities Services Inc.", ("Sorrel Facilities",),
      "00-5187702", "active", "facilities", "6700", "FAC", 30, "Net 30", False,
      ("Sorrel Facilities Services Inc.", "230 Fieldstone Avenue", "Alder Falls, CO 80599"), "1952",
      "billing@sorrel-facilities.example", "low", False, False, False, False, "SFS-"),
    V("VND-0115", "Benfield Insurance Brokers, Inc.", ("Benfield Insurance",),
      "00-6045521", "active", "insurance", "6750", "FIN", 30, "Net 30", False,
      ("Benfield Insurance Brokers, Inc.", "9 Charter Oak Lane", "Denholm, CO 80598"), "3890",
      "premiums@benfield-insurance.example", "low", False, False, False, False, "BIB-"),
    V("VND-0116", "Calder Test Equipment Co.", ("Calder Test Equipment", "Calder Test"),
      "00-4719930", "active", "equipment", "1500", "ENG", 30, "Net 30", True,
      ("Calder Test Equipment Co.", "4100 Instrument Drive", "Bramwell, TX 75999"), "6254",
      "invoicing@calder-test.example", "low", False, True, False, False, "CTE-"),
    V("VND-0117", "Pinecrest Travel Management", ("Pinecrest Travel",),
      "00-8392216", "active", "travel", "6500", "SAL", 15, "Net 15", False,
      ("Pinecrest Travel Management", "300 Concourse Boulevard", "Denholm, CO 80598"), "7321",
      "billing@pinecrest-travel.example", "low", False, False, False, False, "PTM-"),
    V("VND-0118", "Veritrack Logistics Software", ("Veritrack",),
      "00-2051174", "inactive", "software", "6200", "OPS", 30, "Net 30", False,
      ("Veritrack Logistics Software", "12 Relay Court", "Port Ellery, CA 94999"), "0846",
      "billing@veritrack.example", "medium", False, False, False, False, "VLS-"),
    V("VND-0119", "Ironwood Staffing Partners", ("Ironwood Staffing",),
      "00-9917340", "blocked", "staffing", "6320", "HRS", 15, "Net 15", False,
      ("Ironwood Staffing Partners", "55 Commons Way", "Denholm, CO 80598"), "1123",
      "ar@ironwood-staffing.example", "high", True, False, False, False, "ISP-"),
    V("VND-0120", "Nimbus Desk IT Support LLC", ("Nimbus Desk",),
      "00-3725068", "active", "it_services", "6250", "ITS", 30, "Net 30", False,
      ("Nimbus Desk IT Support LLC", "70 Circuit Lane", "Alder Falls, CO 80599"), "5098",
      "billing@nimbusdesk.example", "low", False, False, False, False, "NDS-"),
]
VENDOR_BY_ID = {v.vendor_id: v for v in VENDORS}

# code, name, rate, note
TAX_JURISDICTIONS = [
    ("ALF", "Alder Falls, Colorado (combined state and local)", D("0.0730"),
     "Demo rate for the fictional home jurisdiction; applies to taxable goods delivered to Corvane."),
    ("EXEMPT-MFG", "Manufacturing inputs (exemption certificate on file)", D("0"),
     "Raw materials and components incorporated into products for resale."),
]

# id, vendor, kind, description, start, end, amount basis, not-to-exceed, department, account
@dataclass(frozen=True)
class Contract:
    contract_id: str
    vendor_id: str
    kind: str                     # lease | service | subscription | engagement
    description: str
    start: date
    end: date
    billing: str                  # monthly | annual | as_incurred
    monthly_amount: Decimal | None
    not_to_exceed: Decimal
    department: str
    account: str
    status: str = "active"


CONTRACTS = [
    Contract("CTR-2024-011", "VND-0107", "lease", "Headquarters and production facility lease",
             date(2024, 7, 1), date(2029, 6, 30), "monthly", D("28500.00"), D("1710000.00"), "FAC", "6100"),
    Contract("CTR-2026-003", "VND-0109", "service", "Cloud hosting and data platform (usage-based)",
             date(2026, 1, 1), date(2026, 12, 31), "monthly", None, D("150000.00"), "ITS", "6250"),
    Contract("CTR-2026-005", "VND-0114", "service", "Janitorial and building maintenance",
             date(2026, 1, 1), date(2026, 12, 31), "monthly", D("6200.00"), D("74400.00"), "FAC", "6700"),
    Contract("CTR-2026-006", "VND-0120", "service", "Managed IT help desk",
             date(2026, 1, 1), date(2026, 12, 31), "monthly", D("3400.00"), D("40800.00"), "ITS", "6250"),
    Contract("CTR-2025-019", "VND-0105", "subscription", "Analytics platform subscription, calendar 2026",
             date(2026, 1, 1), date(2026, 12, 31), "annual", None, D("30000.00"), "ITS", "6200"),
    Contract("CTR-2026-007", "VND-0105", "subscription", "Analytics platform subscription, calendar 2027 (renewal)",
             date(2027, 1, 1), date(2027, 12, 31), "annual", None, D("36000.00"), "ITS", "6200"),
    Contract("ENG-2026-002", "VND-0112", "engagement", "Annual financial statement audit and quarterly reviews",
             date(2026, 1, 15), date(2026, 12, 31), "as_incurred", None, D("68000.00"), "FIN", "6310"),
    Contract("ENG-2026-004", "VND-0104", "engagement", "Outside general counsel, flat monthly fee",
             date(2026, 1, 1), date(2026, 12, 31), "monthly", D("5000.00"), D("60000.00"), "LEG", "6300"),
]

# role, label, limit (None = unlimited), permissions
PERSONAS = [
    ("ap_clerk", "Jordan Ellis", "AP Clerk", None,
     "upload;process;correct;request_information;reject_with_reason"),
    ("ap_manager", "Priya Natarajan", "AP Manager", D("50000.00"),
     "approve_po_matched;post;override_request;reject_with_reason;run_payments"),
    ("department_head", "Department Head (acting for the invoice's department)", "Department Head", D("10000.00"),
     "approve_department"),
    ("controller", "Elena Brooks", "Controller", D("25000.00"),
     "approve;post;reverse;close_period;reject_with_reason"),
    ("cfo", "Thomas Reyes", "CFO", None, "approve;reject_with_reason"),
    ("treasury", "Grace Liu", "Treasury Analyst", None, "verify_bank_details;release_payment_hold;run_payments"),
]

# level, role, min, max (None = no maximum), applies to
APPROVAL_MATRIX = [
    (1, "ap_manager", D("0.00"), D("50000.00"), "po_matched",
     "PO-backed invoice that passed the three-way match within tolerance; the PO was approved when issued."),
    (1, "department_head", D("0.00"), D("10000.00"), "non_po", "Non-PO invoice up to $10,000."),
    (2, "controller", D("10000.01"), D("25000.00"), "non_po", "Non-PO invoice above $10,000 up to $25,000."),
    (3, "cfo", D("25000.01"), None, "non_po", "Non-PO invoice above $25,000."),
    (3, "cfo", D("50000.01"), None, "po_matched", "PO-backed invoice above $50,000."),
]


@dataclass(frozen=True)
class POLine:
    line_no: int
    item_code: str
    description: str
    quantity: Decimal
    uom: str
    unit_price: Decimal
    account: str


@dataclass(frozen=True)
class OpenPO:
    po_number: str
    vendor_id: str
    department: str
    order_date: date
    lines: tuple[POLine, ...]
    freight_terms: str                       # prepay_and_add | included
    receipts: tuple[tuple[str, date, int, Decimal], ...]   # (GR number, date, line, quantity)
    approved_by: str = "ap_manager"


# The open purchase orders of the demo scenarios. Historical purchase orders are generated.
OPEN_POS = [
    OpenPO("PO-2026-0398", "VND-0102", "OPS", date(2026, 11, 18),
           (POLine(1, "HS-220", "Humidity sensor chip HS-220", D("1000"), "EA", D("3.80"), "1200"),),
           "included", (("GR-2026-0305", date(2026, 12, 2), 1, D("1000")),)),
    OpenPO("PO-2026-0412", "VND-0101", "OPS", date(2026, 11, 24),
           (POLine(1, "AH-310", "Aluminum sensor housing AH-310", D("500"), "EA", D("14.20"), "1200"),
            POLine(2, "GK-12", "Gasket kit GK-12", D("200"), "EA", D("2.35"), "1200")),
           "prepay_and_add", (("GR-2026-0311", date(2026, 12, 3), 1, D("500")),
                              ("GR-2026-0311", date(2026, 12, 3), 2, D("200")))),
    OpenPO("PO-2026-0415", "VND-0101", "OPS", date(2026, 11, 30),
           (POLine(1, "MB-44", "Stainless mounting bracket MB-44", D("300"), "EA", D("6.75"), "1200"),),
           "included", (("GR-2026-0314", date(2026, 12, 8), 1, D("300")),)),
    OpenPO("PO-2026-0420", "VND-0111", "OPS", date(2026, 12, 1),
           (POLine(1, "EN-75", "Polycarbonate enclosure EN-75", D("2000"), "EA", D("5.10"), "1200"),),
           "included", (("GR-2026-0317", date(2026, 12, 10), 1, D("1200")),)),
]

# Policy parameters (also written to config/policy.yaml by the generator's companion; kept here so the
# generated history obeys the same rules the engine will enforce).
PRICE_TOLERANCE_PCT = D("0.02")
PRICE_TOLERANCE_ABS = D("50.00")
CAPITALIZATION_THRESHOLD = D("5000.00")
PREPAID_THRESHOLD = D("10000.00")
FREIGHT_ALLOWANCE = D("150.00")

# The historical invoice that sample invoice 3 resubmits (paid in November).
DUPLICATE_SOURCE = {
    "vendor_id": "VND-0103", "invoice_number": "NOS-10458", "invoice_date": date(2026, 10, 9),
    "department": "FIN",
    "lines": [("TC-650", "Toner cartridge, high yield", D("12"), "EA", D("64.95")),
              ("CP-500", "Copy paper, case of 10 reams", D("15"), "CS", D("21.80")),
              ("FL-110", "Hanging file folders, box of 50", D("6"), "BX", D("18.40"))],
}


@dataclass
class Scenario:
    number: int
    key: str
    fmt: str                                # pdf | docx | xlsx
    filename: str
    title: str
    description: str
    data: dict = field(default_factory=dict)


SCENARIOS = [
    Scenario(1, "po_three_way_match", "pdf", "01_halvorsen_HAL-24871.pdf", "PO-backed raw materials, fully received",
             "Invoice for components ordered on PO-2026-0412 and received in full; freight added per PO terms."),
    Scenario(2, "non_po_legal_services", "docx", "02_brightwater_vance_BV-2610.docx",
             "Non-PO legal services under an engagement",
             "November flat-fee invoice from outside counsel under engagement ENG-2026-004."),
    Scenario(3, "duplicate_resubmission", "pdf", "03_northgate_10458.pdf", "Resubmission of a paid invoice",
             "The same office-supply invoice paid in November, sent again with its number printed differently."),
    Scenario(4, "price_over_po", "xlsx", "04_keswick_KES-88317.xlsx", "Unit price above the purchase order",
             "Sensor chips billed at a higher unit price than PO-2026-0398 allows."),
    Scenario(5, "unknown_vendor", "pdf", "05_pellmont_PCS-1142.pdf", "Vendor not in the vendor master",
             "Calibration services from a vendor that was never onboarded."),
    Scenario(6, "tax_and_math_error", "docx", "06_ostrava_OLS-30552.docx", "Line extension and tax errors",
             "Lab supplies with a miscalculated line and sales tax at the wrong rate."),
    Scenario(7, "missing_po_correctable", "xlsx", "07_halvorsen_HAL-24903.xlsx", "PO number missing",
             "Brackets received on PO-2026-0415, but the invoice does not print the PO number."),
    Scenario(8, "annual_software_bank_change", "pdf", "08_lumenstack_LSA-2027-001.pdf",
             "Annual software subscription with a bank-detail change",
             "Calendar-2027 subscription under CTR-2026-007, asking for payment to a new bank account."),
]
