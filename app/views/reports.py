"""Accounting & Reports: journal entries, general ledger, AP subledger, statements and AP aging, with CSV files."""

from __future__ import annotations

from decimal import Decimal

import streamlit as st

from app import invoice, state, ui
from apfi.ui_support import format as fmt
from apfi.ui_support import queries


def _reconciled() -> None:
    s = state.session()
    recs = s.reconciliations()
    tb = s.trial_balance()
    ok = all(r.reconciled for r in recs) and tb.balanced
    if ok:
        st.success("Accounting records reconciled", icon=":material/check_circle:")
    else:
        st.error("Accounting records do not reconcile: see the details", icon=":material/error:")
    with st.expander("Reconciliation details"):
        rows = [{"Check": r.name, "Ledger": f"{r.ledger_label}: {fmt.usd(r.ledger)}",
                 "Compared with": f"{r.subledger_label}: {fmt.usd(r.subledger)}",
                 "Difference": fmt.usd(r.ledger - r.subledger), "Result": "Reconciled" if r.reconciled else "Difference"}
                for r in recs]
        rows.append({"Check": "Trial balance", "Ledger": f"Debits {fmt.usd(tb.total_debits)}",
                     "Compared with": f"Credits {fmt.usd(tb.total_credits)}",
                     "Difference": fmt.usd(tb.total_debits - tb.total_credits),
                     "Result": "Reconciled" if tb.balanced else "Difference"})
        ui.table(rows)
        st.caption("Recomputed from the posted journal lines every time this page opens.")


def _journal() -> None:
    s = state.session()
    with s.reader() as conn:
        mine = bool(queries.journal_entries(conn, status="posted", session_only=True, limit=1))
    session_only = st.toggle("This session's entries only", value=mine, key="je_session")
    with s.reader() as conn:
        entries = queries.journal_entries(conn, status="posted", session_only=session_only)
    rows = [{"Entry": e["je_id"], "Date": fmt.day(e["entry_date"]), "Description": e["description"],
             "Invoice": e["doc_id"] or "", "Amount": fmt.usd(e["amount"])} for e in entries]
    if not rows:
        ui.empty("No posted entries in this session yet. Approve and post an invoice first.")
        return
    picked = ui.table(rows, key=f"je_table_{session_only}", select=True, height=320)
    c1, _ = st.columns([1, 4])
    with c1:
        ui.csv_button([{"Entry": e["je_id"], "Date": e["entry_date"], "Source": e["source"], "Invoice": e["doc_id"] or "",
                        "Description": e["description"], "Amount": str(e["amount"])} for e in entries],
                      "journal-entries.csv", key="csv_je")
    if picked is None:
        st.caption("Select an entry to see its debits and credits.")
        return
    e = entries[picked]
    with s.reader() as conn:
        lines = queries.journal_lines(conn, e["je_id"])
    st.markdown(ui.md(f"**{e['je_id']}** · {e['description']}"
                      + (f" · reverses {e['reverses_je_id']}" if e["reverses_je_id"] else "")))
    invoice.journal_table(lines)


def _ledger() -> None:
    s = state.session()
    tb = s.trial_balance()
    accounts = {r.account: f"{r.account} {r.name}" for r in tb.rows}
    default = list(accounts).index("2000") if "2000" in accounts else 0
    account = st.selectbox("Account", list(accounts), index=default, format_func=accounts.get, key="gl_account")
    row = next(r for r in tb.rows if r.account == account)
    lines = s.drill_down(account)
    st.markdown(ui.md(f"**{accounts[account]}** · balance {fmt.usd(row.natural)} · {fmt.plural(len(lines), 'line')}"))
    rows = [{"Date": fmt.day(ln["entry_date"]), "Entry": ln["je_id"], "Invoice": ln["doc_id"] or "",
             "Reference": ln["reference"] or "", "Memo": ln["memo"],
             "Debit": fmt.usd_cents(ln["debit_cents"]) if ln["debit_cents"] else "",
             "Credit": fmt.usd_cents(ln["credit_cents"]) if ln["credit_cents"] else ""} for ln in lines]
    ui.table(rows, height=360)
    ui.csv_button([{"Date": ln["entry_date"], "Entry": ln["je_id"], "Invoice": ln["doc_id"] or "",
                    "Reference": ln["reference"] or "", "Memo": ln["memo"],
                    "Debit": str(Decimal(ln["debit_cents"] or 0) / 100), "Credit": str(Decimal(ln["credit_cents"] or 0) / 100)}
                   for ln in lines], f"general-ledger-{account}.csv", key="csv_gl")
    with st.expander("Trial balance"):
        ui.table([{"Account": f"{r.account} {r.name}", "Debit": fmt.usd(r.net) if r.net > 0 else "",
                   "Credit": fmt.usd(-r.net) if r.net < 0 else ""} for r in tb.rows]
                 + [{"Account": "Total", "Debit": fmt.usd(tb.total_debits), "Credit": fmt.usd(tb.total_credits)}],
                 height=420)
        ui.csv_button([{"Account": r.account, "Name": r.name, "Net debit": str(r.net)} for r in tb.rows],
                      "trial-balance.csv", key="csv_tb")


def _subledger() -> None:
    aging = state.session().ap_aging()
    items = sorted(aging.items, key=lambda ib: (ib[0].vendor_name, ib[0].due_date or aging.as_of))
    rows = [{"Vendor": i.vendor_name, "Invoice": i.invoice_number, "Due date": fmt.day(i.due_date),
             "Amount": fmt.usd(i.amount), "Payment hold": "Yes" if i.payment_hold else ""} for i, _ in items]
    if not rows:
        ui.empty("Nothing is owed.")
        return
    rows.append({"Vendor": "Total owed", "Invoice": "", "Due date": "", "Amount": fmt.usd(aging.total),
                 "Payment hold": ""})
    ui.table(rows, height=420)
    st.caption(ui.md(f"Posted, unpaid invoices. Their total, {fmt.usd(aging.total)}, equals the Accounts Payable "
                     "account in the general ledger."))
    ui.csv_button([{"Vendor": i.vendor_name, "Invoice": i.invoice_number, "Document": i.doc_id,
                    "Due date": str(i.due_date or ""), "Amount": str(i.amount)} for i, _ in items],
                  "ap-subledger.csv", key="csv_sub")


def _section_rows(section, *, sign: int = 1) -> list[dict]:
    rows = [{"Line": f"{a} {n}", "Amount": fmt.usd(v * sign)} for a, n, v in section.lines if v]
    rows.append({"Line": f"Total {section.title.lower()}", "Amount": fmt.usd(section.total * sign)})
    return rows


def _balance_sheet() -> None:
    bs = state.session().balance_sheet()
    left, right = st.columns(2, gap="large")
    with left:
        st.markdown("**Assets**")
        ui.table(_section_rows(bs.assets))
    with right:
        st.markdown("**Liabilities**")
        ui.table(_section_rows(bs.liabilities))
        st.markdown("**Equity**")
        ui.table(_section_rows(bs.equity) + [{"Line": "Current-year earnings", "Amount": fmt.usd(bs.current_earnings)},
                                             {"Line": "Total equity", "Amount": fmt.usd(bs.total_equity)}])
    st.markdown(ui.md(f"Total assets **{fmt.usd(bs.assets.total)}** · total liabilities and equity "
                      f"**{fmt.usd(bs.liabilities.total + bs.total_equity)}**"))
    ui.csv_button([{"Section": s.title, "Account": a, "Name": n, "Amount": str(v)}
                   for s in (bs.assets, bs.liabilities, bs.equity) for a, n, v in s.lines]
                  + [{"Section": "Equity", "Account": "", "Name": "Current-year earnings",
                      "Amount": str(bs.current_earnings)}], "balance-sheet.csv", key="csv_bs")


def _income_statement() -> None:
    env = state.environment()
    inc = state.session().income_statement()
    st.caption(f"{fmt.day(env.fiscal_year_start)} to {fmt.day(env.as_of)}")
    rows = (_section_rows(inc.revenue) + _section_rows(inc.cost_of_sales)
            + [{"Line": "Gross profit", "Amount": fmt.usd(inc.gross_profit)}] + _section_rows(inc.operating_expenses)
            + [{"Line": "Operating income", "Amount": fmt.usd(inc.operating_income)}] + _section_rows(inc.other)
            + [{"Line": "Net income", "Amount": fmt.usd(inc.net_income)}])
    ui.table(rows, height=560)
    ui.csv_button([{"Section": s.title, "Account": a, "Name": n, "Amount": str(v)}
                   for s in (inc.revenue, inc.cost_of_sales, inc.operating_expenses, inc.other) for a, n, v in s.lines]
                  + [{"Section": "", "Account": "", "Name": "Net income", "Amount": str(inc.net_income)}],
                  "income-statement.csv", key="csv_is")


def _aging() -> None:
    aging = state.session().ap_aging()
    buckets = list(aging.buckets)
    by_vendor = [{"Vendor": v, **{("Not yet due" if b == "current" else b): fmt.usd(x) for b, x in amounts.items()},
                  "Total": fmt.usd(sum(amounts.values(), Decimal("0")))} for v, amounts in aging.by_vendor.items()]
    by_vendor.append({"Vendor": "Total", **{("Not yet due" if b == "current" else b): fmt.usd(aging.buckets[b])
                                            for b in buckets}, "Total": fmt.usd(aging.total)})
    ui.table(by_vendor, height=420)
    st.caption(f"As of {fmt.day(aging.as_of)}; ages are days past the due date.")
    ui.csv_button([{"Vendor": v, **{b: str(x) for b, x in amounts.items()}} for v, amounts in aging.by_vendor.items()],
                  "ap-aging.csv", key="csv_aging")


def render() -> None:
    ui.header("Accounting & Reports", f"Double-entry books of {state.company().get('name', 'the company')}, "
                                      f"as of {fmt.day(state.environment().as_of)}.")
    _reconciled()
    tabs = st.tabs(["Journal Entries", "General Ledger", "AP Subledger", "Balance Sheet", "Income Statement",
                    "AP Aging"])
    for tab, part in zip(tabs, (_journal, _ledger, _subledger, _balance_sheet, _income_statement, _aging)):
        with tab:
            part()
