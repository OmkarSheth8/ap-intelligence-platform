"""Accounting & Reports: the books this session's posted invoices and simulated payments produced.

Every figure is computed from the posted journal lines of this session's own ledger, which starts with no
transactions and no balances. Nothing extracted, pending or rejected reaches these reports.
"""

from __future__ import annotations

from decimal import Decimal

import streamlit as st

from app import state, ui
from apfi.ui_support import format as fmt
from apfi.ui_support import queries

EMPTY = "Process and post invoices to generate accounting records."
ZERO = Decimal("0")


def _empty(note: str | None = None) -> None:
    ui.empty(EMPTY, icon=":material/account_balance:")
    if note:
        st.caption(note)


def _reconciled() -> None:
    s = state.session()
    recs, tb = s.reconciliations(), s.trial_balance()
    if all(r.reconciled for r in recs) and tb.balanced:
        st.caption(":material/check_circle: Debits equal credits, and the accounts payable and balance sheet totals "
                   "reconcile with their detail.")
    else:
        st.error("The accounting records do not reconcile: " + ", ".join(r.name for r in recs if not r.reconciled),
                 icon=":material/error:")


def _journal(entries: list[dict]) -> None:
    if not entries:
        _empty()
        return
    rows = []
    with state.session().reader() as conn:
        for e in entries:
            for n, ln in enumerate(queries.journal_lines(conn, e["je_id"])):
                rows.append({"Date": fmt.day(e["entry_date"]) if n == 0 else "", "Entry": e["je_id"] if n == 0 else "",
                             "Description": e["description"] if n == 0 else "",
                             "Account": f"{ln['account']} {ln['account_name']}",
                             "Debit": fmt.usd(ln["debit"]) if ln["debit"] else "",
                             "Credit": fmt.usd(ln["credit"]) if ln["credit"] else ""})
    ui.table(rows, widths={"Description": "large", "Account": "medium"})
    ui.csv_button(rows, "journal-entries.csv", key="csv_je")


def _payables() -> None:
    aging = state.session().ap_aging()
    items = sorted(aging.items, key=lambda ib: (ib[0].vendor_name, ib[0].due_date or aging.as_of))
    if not items:
        _empty("Accounts payable: $0.00. Only posted, unpaid invoices are owed.")
        return
    rows = [{"Vendor": i.vendor_name, "Invoice": i.invoice_number or "", "Invoice date": fmt.day(i.invoice_date),
             "Due date": fmt.day(i.due_date), "Amount": fmt.usd(i.amount),
             "Payment": "On hold (bank details to verify)" if i.payment_hold else "Ready to pay"} for i, _ in items]
    rows.append({"Vendor": "Total owed", "Invoice": "", "Invoice date": "", "Due date": "",
                 "Amount": fmt.usd(aging.total), "Payment": ""})
    ui.table(rows)
    st.caption(ui.md(f"Posted, unpaid invoices. The total, {fmt.usd(aging.total)}, equals the Accounts Payable "
                     "account in the general ledger."))


def _ledger(posted: bool) -> None:
    s = state.session()
    tb = s.trial_balance()
    active = [r for r in tb.rows if r.debit or r.credit]
    if not posted or not active:
        _empty("Every account balance is $0.00.")
        return
    ui.table([{"Account": f"{r.account} {r.name}", "Debits": fmt.usd(r.debit), "Credits": fmt.usd(r.credit),
               "Balance": fmt.usd(r.natural)} for r in active]
             + [{"Account": "Total", "Debits": fmt.usd(sum((r.debit for r in active), ZERO)),
                 "Credits": fmt.usd(sum((r.credit for r in active), ZERO)), "Balance": ""}])
    accounts = {r.account: f"{r.account} {r.name}" for r in active}
    account = st.selectbox("Account detail", list(accounts), format_func=accounts.get, key="gl_account")
    lines = s.drill_down(account)
    ui.table([{"Date": fmt.day(ln["entry_date"]), "Entry": ln["je_id"], "Memo": ln["memo"],
               "Debit": fmt.usd_cents(ln["debit_cents"]) if ln["debit_cents"] else "",
               "Credit": fmt.usd_cents(ln["credit_cents"]) if ln["credit_cents"] else ""} for ln in lines])


def _section_rows(section, *, sign: int = 1) -> list[dict]:
    rows = [{"Line": f"{a} {n}", "Amount": fmt.usd(v * sign)} for a, n, v in section.lines if v]
    title = {"Asset": "assets", "Liability": "liabilities", "Equity": "equity"}.get(section.title,
                                                                                    section.title.lower())
    rows.append({"Line": f"Total {title}", "Amount": fmt.usd(section.total * sign)})
    return rows


def _balance_sheet(posted: bool) -> None:
    bs = state.session().balance_sheet()
    if not posted:
        _empty("Total assets $0.00 · total liabilities and equity $0.00.")
        return
    st.caption(f"As of {fmt.day(bs.as_of)}")
    left, right = st.columns(2, gap="large")
    with left:
        st.markdown("**Assets**")
        ui.table(_section_rows(bs.assets))
    with right:
        st.markdown("**Liabilities**")
        ui.table(_section_rows(bs.liabilities))
        st.markdown("**Equity**")
        ui.table([{"Line": f"{a} {n}", "Amount": fmt.usd(v)} for a, n, v in bs.equity.lines if v]
                 + [{"Line": "Current-period result (expenses posted this session)",
                     "Amount": fmt.usd(bs.current_earnings)},
                    {"Line": "Total equity", "Amount": fmt.usd(bs.total_equity)}])
    st.markdown(ui.md(f"Total assets **{fmt.usd(bs.assets.total)}** · total liabilities and equity "
                      f"**{fmt.usd(bs.liabilities.total + bs.total_equity)}**"))
    notes = ["There are no opening balances, so equity shows only the result of the expenses posted here."]
    if any(v < 0 for _, _, v in bs.assets.lines):
        notes.append("Cash is negative because simulated payments were recorded without any cash balance to "
                     "start from; no cash was invented to offset it.")
    st.caption(" ".join(notes))


def _income_statement(posted: bool) -> None:
    env = state.environment()
    inc = state.session().income_statement()
    if not posted:
        _empty("Revenue $0.00 · expenses $0.00 · net result $0.00.")
        return
    st.caption(f"{fmt.day(env.fiscal_year_start)} to {fmt.day(env.as_of)}")
    rows = []
    for section in (inc.revenue, inc.cost_of_sales, inc.operating_expenses, inc.other):
        if any(v for _, _, v in section.lines):
            rows += _section_rows(section)
    rows.append({"Line": "Net income (loss)", "Amount": fmt.usd(inc.net_income)})
    ui.table(rows)
    st.caption("Only the expenses on invoices posted in this session appear. No revenue is recorded: this tool "
               "processes vendor invoices only, so none is invented.")


def _cash_flow(posted: bool) -> None:
    cf = state.session().cash_flow()
    if not posted:
        _empty("Opening cash $0.00 · net change $0.00 · closing cash $0.00.")
        return
    st.caption(f"{fmt.day(cf.start)} to {fmt.day(cf.end)} · direct method")
    rows = [{"Line": "Opening cash", "Amount": fmt.usd(cf.opening)}]
    rows += [{"Line": f"Operating activities: {label}", "Amount": fmt.usd(amount)} for label, amount in cf.lines]
    if not cf.lines:
        rows.append({"Line": "Operating activities: no cash movements", "Amount": fmt.usd(ZERO)})
    rows += [{"Line": "Net change in cash", "Amount": fmt.usd(cf.net_change)},
             {"Line": "Closing cash", "Amount": fmt.usd(cf.closing)}]
    ui.table(rows)
    st.caption("Posting an invoice moves no cash: only a recorded (simulated) payment does.")


def _aging() -> None:
    aging = state.session().ap_aging()
    if not aging.items:
        _empty("Every aging bucket is $0.00.")
        return
    names = {b: ("Not yet due" if b == "current" else f"{b} days" if b[0].isdigit() else b.capitalize())
             for b in aging.buckets}
    rows = [{"Vendor": v, **{names[b]: fmt.usd(x) for b, x in amounts.items()},
             "Total": fmt.usd(sum(amounts.values(), ZERO))} for v, amounts in aging.by_vendor.items()]
    rows.append({"Vendor": "Total", **{names[b]: fmt.usd(aging.buckets[b]) for b in aging.buckets},
                 "Total": fmt.usd(aging.total)})
    ui.table(rows)
    st.caption(f"As of {fmt.day(aging.as_of)}; ages are days past the due date.")


def render() -> None:
    ui.header("Accounting & Reports", "Financial records generated from your processed invoices.")
    with state.session().reader() as conn:
        entries = queries.journal_entries(conn, status="posted", session_only=True)
    posted = bool(entries)
    st.caption(":material/info: Session-generated reports: they start from zero balances and include only the "
               "invoices posted and the payments recorded in this session. They are not a company's complete "
               "financial statements.")
    if posted:
        _reconciled()
    tabs = st.tabs(["Journal Entries", "Accounts Payable", "General Ledger", "Balance Sheet", "Income Statement",
                    "Cash Flow Statement", "AP Aging"])
    parts = (lambda: _journal(entries), _payables, lambda: _ledger(posted), lambda: _balance_sheet(posted),
             lambda: _income_statement(posted), lambda: _cash_flow(posted), _aging)
    for tab, part in zip(tabs, parts):
        with tab:
            part()

