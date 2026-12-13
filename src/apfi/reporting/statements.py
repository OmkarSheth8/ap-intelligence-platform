"""Financial reports from the general ledger and the AP subledger. Read-only; every figure is Decimal.

Everything is computed from posted journal lines (the general ledger) or from invoice records (the AP
subledger), never from each other, so the reconciliations compare two independent sources:

- trial balance: total debits = total credits;
- accounts payable: AP control account = open posted invoices less unapplied credit notes;
- goods received not invoiced: GRNI account = receipts less what invoices cleared at PO prices;
- balance sheet: assets = liabilities + equity + current-year earnings.

Pending, rejected and held invoices never appear in the general ledger; they are reported separately as the
AP pipeline.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from apfi.money import from_cents

ZERO = Decimal("0")
POSTED = "e.status = 'posted'"
AGING_BUCKETS = (("current", None, 0), ("1-30", 1, 30), ("31-60", 31, 60), ("61-90", 61, 90), ("over 90", 91, None))


@dataclass(frozen=True)
class AccountBalance:
    account: str
    name: str
    type: str
    subtype: str
    debit: Decimal
    credit: Decimal

    @property
    def net(self) -> Decimal:
        """Debit-positive."""
        return self.debit - self.credit

    @property
    def natural(self) -> Decimal:
        """Positive in the account's normal direction (credit for liabilities, equity and revenue)."""
        return self.net if self.type in ("asset", "expense") else -self.net


@dataclass(frozen=True)
class Reconciliation:
    name: str
    ledger: Decimal
    subledger: Decimal
    ledger_label: str
    subledger_label: str

    @property
    def difference(self) -> Decimal:
        return self.ledger - self.subledger

    @property
    def reconciled(self) -> bool:
        return self.difference == 0


def _date_filter(through: date | None, start: date | None = None) -> tuple[str, list]:
    clauses, args = [], []
    if start:
        clauses.append("e.entry_date >= ?")
        args.append(start.isoformat())
    if through:
        clauses.append("e.entry_date <= ?")
        args.append(through.isoformat())
    return "".join(f" AND {c}" for c in clauses), args


def balances(conn: sqlite3.Connection, *, through: date | None = None, start: date | None = None) -> list[AccountBalance]:
    where, args = _date_filter(through, start)
    rows = conn.execute(
        f"SELECT a.account, a.name, a.type, a.subtype, COALESCE(SUM(l.debit_cents), 0) AS d, "
        f"COALESCE(SUM(l.credit_cents), 0) AS c FROM accounts a "
        f"LEFT JOIN journal_lines l ON l.account = a.account "
        f"LEFT JOIN journal_entries e ON e.je_id = l.je_id "
        f"WHERE l.je_id IS NULL OR ({POSTED}{where}) GROUP BY a.account ORDER BY a.account", args).fetchall()
    out = []
    for r in rows:
        out.append(AccountBalance(r["account"], r["name"], r["type"], r["subtype"], from_cents(r["d"]),
                                  from_cents(r["c"])))
    return out


@dataclass
class TrialBalance:
    rows: list[AccountBalance]

    @property
    def total_debits(self) -> Decimal:
        return sum((r.net for r in self.rows if r.net > 0), ZERO)

    @property
    def total_credits(self) -> Decimal:
        return sum((-r.net for r in self.rows if r.net < 0), ZERO)

    @property
    def balanced(self) -> bool:
        return self.total_debits == self.total_credits


def trial_balance(conn: sqlite3.Connection, *, through: date | None = None) -> TrialBalance:
    return TrialBalance([r for r in balances(conn, through=through) if r.net != 0])


@dataclass
class Section:
    title: str
    lines: list[tuple[str, str, Decimal]] = field(default_factory=list)   # account, name, amount

    @property
    def total(self) -> Decimal:
        return sum((amount for _, _, amount in self.lines), ZERO)


@dataclass
class BalanceSheet:
    as_of: date
    assets: Section
    liabilities: Section
    equity: Section
    current_earnings: Decimal

    @property
    def total_equity(self) -> Decimal:
        return self.equity.total + self.current_earnings

    @property
    def balanced(self) -> bool:
        return self.assets.total == self.liabilities.total + self.total_equity


def balance_sheet(conn: sqlite3.Connection, as_of: date, *, fiscal_year_start: date) -> BalanceSheet:
    rows = balances(conn, through=as_of)
    sections = {t: Section(t.capitalize()) for t in ("asset", "liability", "equity")}
    for r in rows:
        if r.type in sections and r.net != 0:
            sections[r.type].lines.append((r.account, r.name, r.natural if r.type != "asset" else r.net))
    earnings = income_statement(conn, start=fiscal_year_start, end=as_of).net_income
    # Earnings of earlier years are in retained earnings (closed at the opening balance).
    return BalanceSheet(as_of, sections["asset"], sections["liability"], sections["equity"], earnings)


@dataclass
class IncomeStatement:
    start: date
    end: date
    revenue: Section
    cost_of_sales: Section
    operating_expenses: Section
    other: Section                      # other income (positive) and expense (negative)

    @property
    def gross_profit(self) -> Decimal:
        return self.revenue.total - self.cost_of_sales.total

    @property
    def operating_income(self) -> Decimal:
        return self.gross_profit - self.operating_expenses.total

    @property
    def net_income(self) -> Decimal:
        return self.operating_income + self.other.total


def income_statement(conn: sqlite3.Connection, *, start: date, end: date) -> IncomeStatement:
    rows = balances(conn, through=end, start=start)
    revenue, cogs, opex, other = (Section("Revenue"), Section("Cost of sales"), Section("Operating expenses"),
                                  Section("Other income and expense"))
    for r in rows:
        if r.net == 0:
            continue
        if r.type == "revenue" and r.subtype == "other_income":
            other.lines.append((r.account, r.name, r.natural))
        elif r.type == "revenue":
            revenue.lines.append((r.account, r.name, r.natural))
        elif r.type == "expense" and r.subtype == "cost_of_sales":
            cogs.lines.append((r.account, r.name, r.natural))
        elif r.type == "expense" and r.subtype == "other_expense":
            other.lines.append((r.account, r.name, -r.natural))
        elif r.type == "expense":
            opex.lines.append((r.account, r.name, r.natural))
    return IncomeStatement(start, end, revenue, cogs, opex, other)


# ------------------------------------------------------------------------------- AP subledger


@dataclass(frozen=True)
class OpenItem:
    doc_id: str
    vendor_id: str
    vendor_name: str
    doc_type: str
    invoice_number: str | None
    invoice_date: date | None
    due_date: date | None
    amount: Decimal
    payment_hold: bool

    def days_past_due(self, as_of: date) -> int:
        return (as_of - self.due_date).days if self.due_date else 0


def open_items(conn: sqlite3.Connection) -> list[OpenItem]:
    """Posted invoices not yet paid and posted credit notes not yet applied (the AP subledger)."""
    rows = conn.execute(
        "SELECT i.*, v.legal_name, EXISTS (SELECT 1 FROM holds h WHERE h.doc_id = i.doc_id AND h.status = 'active' "
        "AND h.kind = 'payment') AS on_hold FROM invoices i JOIN vendors v USING (vendor_id) "
        "WHERE i.status = 'posted' ORDER BY i.due_date, i.doc_id").fetchall()
    return [OpenItem(r["doc_id"], r["vendor_id"], r["legal_name"], r["doc_type"], r["invoice_number"],
                     date.fromisoformat(r["invoice_date"]) if r["invoice_date"] else None,
                     date.fromisoformat(r["due_date"]) if r["due_date"] else None, from_cents(r["total_cents"]),
                     bool(r["on_hold"])) for r in rows]


def account_balance(conn: sqlite3.Connection, account: str, *, through: date | None = None) -> Decimal:
    where, args = _date_filter(through)
    cents = conn.execute(f"SELECT COALESCE(SUM(l.debit_cents - l.credit_cents), 0) FROM journal_lines l JOIN "
                         f"journal_entries e USING (je_id) WHERE {POSTED} AND l.account = ?{where}",
                         (account, *args)).fetchone()[0]
    return from_cents(cents)


@dataclass
class Aging:
    as_of: date
    buckets: dict[str, Decimal]
    by_vendor: dict[str, dict[str, Decimal]]
    items: list[tuple[OpenItem, str]]

    @property
    def total(self) -> Decimal:
        return sum(self.buckets.values(), ZERO)


def bucket_of(days_past_due: int) -> str:
    for name, low, high in AGING_BUCKETS:
        if (low is None or days_past_due >= low) and (high is None or days_past_due <= high):
            return name
    return AGING_BUCKETS[-1][0]


def ap_aging(conn: sqlite3.Connection, as_of: date) -> Aging:
    buckets = {name: ZERO for name, _, _ in AGING_BUCKETS}
    by_vendor: dict[str, dict[str, Decimal]] = {}
    items = []
    for item in open_items(conn):
        bucket = bucket_of(item.days_past_due(as_of))
        buckets[bucket] += item.amount
        vendor = by_vendor.setdefault(item.vendor_name, {name: ZERO for name, _, _ in AGING_BUCKETS})
        vendor[bucket] += item.amount
        items.append((item, bucket))
    return Aging(as_of, buckets, by_vendor, items)


CASH_FLOW_LABELS = {"ap_payment": "Payments to vendors", "reversal": "Reversed cash entries",
                    "opening": "Opening balance", "summary": "Other recorded cash movements"}


@dataclass
class CashFlow:
    """Cash movements from the posted journal lines on the cash accounts (direct method): an unpaid invoice moves
    no cash, so only payments and other entries that touch cash appear."""

    start: date
    end: date
    opening: Decimal
    lines: list[tuple[str, Decimal]]            # (activity, net cash in(+)/out(-))

    @property
    def net_change(self) -> Decimal:
        return sum((amount for _, amount in self.lines), ZERO)

    @property
    def closing(self) -> Decimal:
        return self.opening + self.net_change


def cash_flow(conn: sqlite3.Connection, cash_accounts: tuple[str, ...], *, start: date, end: date) -> CashFlow:
    marks = ",".join("?" * len(cash_accounts))
    opening = from_cents(conn.execute(
        f"SELECT COALESCE(SUM(l.debit_cents - l.credit_cents), 0) FROM journal_lines l JOIN journal_entries e "
        f"USING (je_id) WHERE {POSTED} AND l.account IN ({marks}) AND e.entry_date < ?",
        (*cash_accounts, start.isoformat())).fetchone()[0])
    lines = [(CASH_FLOW_LABELS.get(source, source.replace("_", " ").capitalize()), from_cents(cents))
             for source, cents in conn.execute(
                 f"SELECT e.source, SUM(l.debit_cents - l.credit_cents) FROM journal_lines l JOIN journal_entries e "
                 f"USING (je_id) WHERE {POSTED} AND l.account IN ({marks}) AND e.entry_date BETWEEN ? AND ? "
                 f"GROUP BY e.source ORDER BY e.source", (*cash_accounts, start.isoformat(), end.isoformat()))]
    return CashFlow(start, end, opening, lines)


def grni_subledger(conn: sqlite3.Connection) -> Decimal:
    """Goods received with a receipt accrual less what posted (or paid) invoices cleared: billed quantity x PO unit
    price. A reversed invoice no longer clears anything, so its goods are back in GRNI. A receipt without an accrual
    (a receiving record only) never entered GRNI, and an invoice for its goods records them directly."""
    received = from_cents(conn.execute(
        "SELECT COALESCE(SUM(amount_cents), 0) FROM goods_receipts WHERE je_id IS NOT NULL").fetchone()[0])
    cleared = ZERO
    for qty, price in conn.execute(
            "SELECT il.quantity, pl.unit_price FROM invoice_lines il JOIN invoices i USING (doc_id) "
            "JOIN po_lines pl ON pl.po_number = il.po_number AND pl.line_no = il.po_line "
            "WHERE i.status IN ('posted', 'paid') AND i.doc_type = 'invoice' AND il.quantity IS NOT NULL "
            "AND EXISTS (SELECT 1 FROM goods_receipts g WHERE g.po_number = il.po_number "
            "AND g.line_no = il.po_line AND g.je_id IS NOT NULL)"):
        cleared += Decimal(qty) * Decimal(price)
    return (received - cleared).quantize(Decimal("0.01"))


def reconciliations(conn: sqlite3.Connection, *, ap_account: str, grni_account: str, as_of: date,
                    fiscal_year_start: date) -> list[Reconciliation]:
    tb = trial_balance(conn)
    bs = balance_sheet(conn, as_of, fiscal_year_start=fiscal_year_start)
    return [
        Reconciliation("Trial balance", tb.total_debits, tb.total_credits, "total debits", "total credits"),
        Reconciliation("Accounts payable", -account_balance(conn, ap_account),
                       sum((i.amount for i in open_items(conn)), ZERO), f"AP control account {ap_account}",
                       "open invoices less unapplied credit notes"),
        Reconciliation("Goods received not invoiced", -account_balance(conn, grni_account), grni_subledger(conn),
                       f"GRNI account {grni_account}", "receipts not yet invoiced at PO prices"),
        Reconciliation("Balance sheet", bs.assets.total, bs.liabilities.total + bs.total_equity, "total assets",
                       "liabilities + equity + current-year earnings"),
    ]


# ------------------------------------------------------------------------------- analysis


def pipeline(conn: sqlite3.Connection) -> list[dict]:
    """Every document outside the general ledger by status: what is pending, held or refused."""
    return [dict(r) for r in conn.execute(
        "SELECT status, COUNT(*) AS documents, COALESCE(SUM(total_cents), 0) AS cents FROM invoices "
        "WHERE origin <> 'history' GROUP BY status ORDER BY status")]


def vendor_analysis(conn: sqlite3.Connection, *, start: date, end: date) -> list[dict]:
    """Spend posted per vendor (invoice totals in the period) with the open balance and session exceptions."""
    rows = conn.execute(
        "SELECT v.vendor_id, v.legal_name, v.category, v.status, v.risk, "
        "COALESCE(SUM(CASE WHEN i.status IN ('posted', 'paid', 'applied') AND i.invoice_date BETWEEN ? AND ? "
        "THEN i.total_cents END), 0) AS spend, "
        "COALESCE(SUM(CASE WHEN i.status = 'posted' THEN i.total_cents END), 0) AS open_cents, "
        "COUNT(CASE WHEN i.status IN ('posted', 'paid') AND i.invoice_date BETWEEN ? AND ? THEN 1 END) AS invoices, "
        "COUNT(CASE WHEN i.status = 'exception' THEN 1 END) AS exceptions "
        "FROM vendors v LEFT JOIN invoices i USING (vendor_id) GROUP BY v.vendor_id ORDER BY spend DESC",
        (start.isoformat(), end.isoformat(), start.isoformat(), end.isoformat())).fetchall()
    return [{"vendor_id": r["vendor_id"], "vendor": r["legal_name"], "category": r["category"], "status": r["status"],
             "risk": r["risk"], "spend": from_cents(r["spend"]), "open_balance": from_cents(r["open_cents"]),
             "invoices": r["invoices"], "exceptions": r["exceptions"]} for r in rows]


def department_analysis(conn: sqlite3.Connection, *, start: date, end: date) -> list[dict]:
    """Expense by department from posted journal lines (the general ledger)."""
    rows = conn.execute(
        "SELECT COALESCE(l.department, '—') AS department, d.name AS name, a.account, a.name AS account_name, "
        "SUM(l.debit_cents - l.credit_cents) AS cents FROM journal_lines l JOIN journal_entries e USING (je_id) "
        "JOIN accounts a ON a.account = l.account LEFT JOIN departments d ON d.department = l.department "
        f"WHERE {POSTED} AND a.type = 'expense' AND e.entry_date BETWEEN ? AND ? "
        "GROUP BY l.department, a.account ORDER BY l.department, a.account",
        (start.isoformat(), end.isoformat())).fetchall()
    return [{"department": r["department"], "department_name": r["name"] or "Unassigned", "account": r["account"],
             "account_name": r["account_name"], "amount": from_cents(r["cents"])} for r in rows]


def risk_summary(conn: sqlite3.Connection) -> dict:
    """Controls and holds across this session's documents."""
    latest = ("SELECT cr.* FROM control_results cr JOIN (SELECT doc_id, MAX(run_id) AS run_id FROM validation_runs "
              "GROUP BY doc_id) last USING (doc_id, run_id)")
    by_control = [dict(r) for r in conn.execute(
        f"SELECT control_id, name, outcome, COUNT(*) AS documents FROM ({latest}) "
        "WHERE outcome IN ('fail', 'review') GROUP BY control_id, outcome ORDER BY control_id")]
    holds = [dict(r) for r in conn.execute(
        "SELECT kind, control_id, COUNT(*) AS documents FROM holds WHERE status = 'active' GROUP BY kind, control_id")]
    return {"by_control": by_control, "active_holds": holds,
            "payment_change_requests": conn.execute(
                f"SELECT COUNT(*) FROM ({latest}) WHERE control_id = 'CTL-05' AND outcome = 'fail'").fetchone()[0],
            "duplicates_stopped": conn.execute("SELECT COUNT(*) FROM invoices WHERE status = 'duplicate'").fetchone()[0]}


def drill_down(conn: sqlite3.Connection, account: str, *, start: date | None = None, end: date | None = None,
               limit: int = 200) -> list[dict]:
    """The posted lines behind an account balance, with their entry and source document."""
    where, args = _date_filter(end, start)
    return [dict(r) for r in conn.execute(
        f"SELECT e.je_id, e.entry_date, e.source, e.reference, e.description, e.doc_id, l.department, "
        f"l.debit_cents, l.credit_cents, l.memo FROM journal_lines l JOIN journal_entries e USING (je_id) "
        f"WHERE {POSTED} AND l.account = ?{where} ORDER BY e.entry_date DESC, e.je_id DESC LIMIT ?",
        (account, *args, limit))]
