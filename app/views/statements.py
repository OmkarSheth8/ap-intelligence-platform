"""Financial Statements: balance sheet, income statement, AP aging, liabilities, vendor and department analysis."""

from __future__ import annotations

from decimal import Decimal

import altair as alt
import pandas as pd
import streamlit as st

from app import state, ui
from apfi.ui_support import format as fmt


def _section(section, *, sign: int = 1) -> None:
    rows = [{"Account": f"{a} {n}", "Amount": fmt.usd(v * sign)} for a, n, v in section.lines if v]
    rows.append({"Account": f"Total {section.title.lower()}", "Amount": fmt.usd(section.total * sign)})
    st.markdown(f"**{section.title}**")
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")


def _balance_sheet() -> None:
    bs = state.session().balance_sheet()
    left, right = st.columns(2, gap="large")
    with left:
        _section(bs.assets)
    with right:
        _section(bs.liabilities)
        _section(bs.equity)
        st.markdown(ui.md(f"Current-year earnings: **{fmt.usd(bs.current_earnings)}**"))
        st.markdown(ui.md(f"Total liabilities and equity: **{fmt.usd(bs.liabilities.total + bs.total_equity)}**"))
    st.markdown(ui.md(f"{':material/check_circle:' if bs.balanced else ':material/error:'} Assets "
                      f"{fmt.usd(bs.assets.total)} = liabilities + equity "
                      f"{fmt.usd(bs.liabilities.total + bs.total_equity)}"
                      + ("" if bs.balanced else " · NOT BALANCED")))


def _income_statement() -> None:
    inc = state.session().income_statement()
    _section(inc.revenue)
    _section(inc.cost_of_sales)
    st.markdown(ui.md(f"Gross profit: **{fmt.usd(inc.gross_profit)}**"))
    _section(inc.operating_expenses)
    st.markdown(ui.md(f"Operating income: **{fmt.usd(inc.operating_income)}**"))
    _section(inc.other)
    st.markdown(ui.md(f"**Net income {fmt.day(state.environment().fiscal_year_start)} to "
                      f"{fmt.day(state.environment().as_of)}: {fmt.usd(inc.net_income)}**"))


def _aging() -> None:
    aging = state.session().ap_aging()
    frame = pd.DataFrame([{"Vendor": vendor, **{k: float(v) for k, v in buckets.items()}}
                          for vendor, buckets in aging.by_vendor.items()])
    if frame.empty:
        st.caption("No open AP.")
        return
    long = frame.melt(id_vars="Vendor", var_name="Bucket", value_name="Amount")
    st.altair_chart(alt.Chart(long[long["Amount"] != 0]).mark_bar().encode(
        y=alt.Y("Vendor:N", sort="-x", title=None), x=alt.X("Amount:Q", title="USD"),
        color=alt.Color("Bucket:N", sort=list(aging.buckets)),
        tooltip=["Vendor", "Bucket", alt.Tooltip("Amount:Q", format="$,.2f")]).properties(height=260),
        width="stretch")
    st.dataframe(pd.DataFrame([{"Document": i.doc_id, "Vendor": i.vendor_name, "Invoice": i.invoice_number,
                                "Due": fmt.day(i.due_date), "Days past due": max(i.days_past_due(aging.as_of), 0),
                                "Bucket": bucket, "Amount": fmt.usd(i.amount),
                                "Payment hold": "yes" if i.payment_hold else ""} for i, bucket in aging.items]),
                 hide_index=True, width="stretch")
    st.caption(ui.md(f"Total open AP {fmt.usd(aging.total)} = AP control account (see reconciliations)."))


def _liabilities() -> None:
    bs = state.session().balance_sheet()
    st.dataframe(pd.DataFrame([{"Account": f"{a} {n}", "Balance": fmt.usd(v)} for a, n, v in bs.liabilities.lines if v]),
                 hide_index=True, width="stretch")
    pipeline = state.session().pipeline()
    if pipeline:
        st.markdown("**Not yet in the ledger** (this session's documents outside the general ledger)")
        st.dataframe(pd.DataFrame([{"Status": ui.status_text(p["status"]), "Documents": p["documents"],
                                    "Printed totals": fmt.usd_cents(p["cents"])} for p in pipeline
                                   if p["status"] not in ("posted", "paid", "applied", "reversed")]),
                     hide_index=True, width="stretch")
        st.caption("Pending, held and rejected invoices are not liabilities in the ledger until they are posted.")


def _vendors_departments() -> None:
    s = state.session()
    vendors = [v for v in s.vendor_analysis() if v["spend"] or v["open_balance"]]
    st.markdown("**Spend by vendor (fiscal year to date)**")
    if vendors:
        frame = pd.DataFrame([{"Vendor": v["vendor"], "Spend": float(v["spend"])} for v in vendors[:12]])
        st.altair_chart(alt.Chart(frame).mark_bar(cornerRadius=3).encode(
            y=alt.Y("Vendor:N", sort="-x", title=None), x=alt.X("Spend:Q", title="USD"),
            tooltip=["Vendor", alt.Tooltip("Spend:Q", format="$,.2f")]).properties(height=320), width="stretch")
    depts: dict[str, Decimal] = {}
    for row in s.department_analysis():
        key = f"{row['department']} {row['department_name']}"
        depts[key] = depts.get(key, Decimal("0")) + row["amount"]
    st.markdown("**Expense by department (posted, fiscal year to date)**")
    st.dataframe(pd.DataFrame([{"Department": k, "Expense": fmt.usd(v)} for k, v in sorted(depts.items(),
                                                                                          key=lambda kv: -kv[1])]),
                 hide_index=True, width="stretch")


def _reconciliations() -> None:
    for r in state.session().reconciliations():
        with st.container(border=True):
            st.markdown(ui.md(f"{':material/check_circle:' if r.reconciled else ':material/error:'} **{r.name}**"))
            st.caption(ui.md(f"{r.ledger_label}: {fmt.usd(r.ledger)} · {r.subledger_label}: {fmt.usd(r.subledger)} · "
                             f"difference {fmt.usd(r.ledger - r.subledger)}"))


def render() -> None:
    env = state.environment()
    ui.header("Financial Statements", f"Fiscal year {env.fiscal_year_start.year}, as of {fmt.day(env.as_of)}")
    ui.notice(env.loaded.settings.app.demo_as_of)
    tabs = st.tabs(["Balance sheet", "Income statement", "AP aging", "Outstanding liabilities",
                    "Vendors & departments", "Reconciliations"])
    for tab, part in zip(tabs, (_balance_sheet, _income_statement, _aging, _liabilities, _vendors_departments,
                                _reconciliations)):
        with tab:
            part()
