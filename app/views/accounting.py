"""Accounting: journal entries, general-ledger drill-down, trial balance, simulated payments, reversals, periods."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from app import components, state, ui
from apfi.ui_support import format as fmt
from apfi.ui_support import queries
from apfi.workflow.lifecycle import WorkflowError


def _journal() -> None:
    s = state.session()
    with s.reader() as conn:
        periods = [p["period"] for p in queries.periods(conn)]
    c1, c2, c3, c4 = st.columns(4)
    source = c1.selectbox("Source", ["", "ap_invoice", "ap_credit", "payment", "reversal", "receipt", "opening",
                                     "summary", "adjustment"], format_func=lambda v: v or "All")
    status = c2.selectbox("Status", ["", "posted", "draft", "discarded"], format_func=lambda v: v or "All")
    period = c3.selectbox("Period", [""] + periods[::-1], format_func=lambda v: v or "All")
    session_only = c4.toggle("This session only", value=False)
    with s.reader() as conn:
        entries = queries.journal_entries(conn, source=source or None, status=status or None, period=period or None,
                                          session_only=session_only)
    frame = pd.DataFrame([{"Entry": e["je_id"], "Date": fmt.day(e["entry_date"]), "Period": e["period"],
                           "Source": e["source"], "Status": e["status"], "Document": e["doc_id"] or "",
                           "Description": e["description"], "Amount": fmt.usd(e["amount"])} for e in entries])
    st.caption(f"{fmt.plural(len(entries), 'entry', 'entries')} (latest first, up to 300)")
    event = st.dataframe(frame, hide_index=True, width="stretch", on_select="rerun",
                         selection_mode="single-row", key="je_table")
    rows = event.selection.rows if event and event.selection else []
    if rows:
        e = entries[rows[0]]
        with s.reader() as conn:
            lines = queries.journal_lines(conn, e["je_id"])
        st.markdown(ui.md(f"**{e['je_id']}** · {e['description']}"
                          + (f" · reverses {e['reverses_je_id']}" if e["reverses_je_id"] else "")))
        components.journal_table(lines)
        debit = sum((ln["debit"] or 0 for ln in lines), 0)
        credit = sum((ln["credit"] or 0 for ln in lines), 0)
        st.caption(ui.md(f"Debits {fmt.usd(debit)} · credits {fmt.usd(credit)} · "
                         f"{'balanced' if debit == credit else 'NOT BALANCED'}"
                         + (f" · posted by {ui.role_label(e['posted_by_role'])} ({e['posted_by_name']})"
                            if e["posted_by_role"] else "")))


def _ledger() -> None:
    s = state.session()
    tb = s.trial_balance()
    accounts = {r.account: f"{r.account} {r.name}" for r in tb.rows}
    account = st.selectbox("Account", list(accounts), format_func=accounts.get, key="gl_account")
    if not account:
        return
    row = next(r for r in tb.rows if r.account == account)
    st.metric(f"Balance of {accounts[account]}", fmt.usd(row.net),
              help="Debits minus credits of posted entries (a credit balance is negative).")
    lines = s.drill_down(account)
    st.dataframe(pd.DataFrame([{"Entry": ln["je_id"], "Date": fmt.day(ln["entry_date"]), "Source": ln["source"],
                                "Document": ln["doc_id"] or "", "Reference": ln["reference"] or "",
                                "Department": ln["department"] or "",
                                "Debit": fmt.usd_cents(ln["debit_cents"]) if ln["debit_cents"] else "",
                                "Credit": fmt.usd_cents(ln["credit_cents"]) if ln["credit_cents"] else "",
                                "Memo": ln["memo"]} for ln in lines]), hide_index=True, width="stretch")
    st.caption("Every figure traces to posted journal lines, and each line to its entry and source document.")


def _trial_balance() -> None:
    tb = state.session().trial_balance()
    st.dataframe(pd.DataFrame([{"Account": r.account, "Name": r.name, "Type": r.type,
                                "Debit": fmt.usd(r.net) if r.net > 0 else "",
                                "Credit": fmt.usd(-r.net) if r.net < 0 else ""} for r in tb.rows]),
                 hide_index=True, width="stretch", height=520)
    st.markdown(ui.md(f"**Totals:** debits {fmt.usd(tb.total_debits)} · credits {fmt.usd(tb.total_credits)} · "
                      f"{':material/check_circle: balanced' if tb.balanced else ':material/error: NOT BALANCED'}"))


def _payments() -> None:
    s = state.session()
    with s.reader() as conn:
        payable = [p for p in queries.payable(conn) if p["session"]]
        done = queries.payments(conn)
    st.caption("Payments are simulated: a payment run records the payment and its journal entry (Dr Accounts "
               "Payable, Cr Cash) to the vendor's verified account on file. Nothing reaches a bank.")
    if not state.can("run_payments"):
        st.caption("Payment runs are made by Treasury or the AP Manager. Switch persona in the sidebar.")
    if not payable:
        st.caption("No posted invoice from this session is open. Post invoices in the Approval Center first.")
    else:
        options = {p["doc_id"]: f"{p['doc_id']} · {p['vendor']} · {fmt.usd(p['amount'])}"
                   + (f" · BLOCKED: {p['blocked']}" if p["blocked"] else "") for p in payable}
        eligible = [p["doc_id"] for p in payable if not p["blocked"]]
        chosen = st.multiselect("Invoices and credit notes to pay", list(options), default=eligible,
                                format_func=options.get)
        when = st.date_input("Payment date", value=state.environment().as_of)
        if st.button("Run payment (simulated)", type="primary", disabled=not chosen or not state.can("run_payments"),
                     icon=":material/payments:"):
            try:
                ids = s.pay(chosen, actor=state.actor(), payment_date=when)
                st.toast(f"Recorded {', '.join(ids)}", icon=":material/payments:")
                st.rerun()
            except WorkflowError as exc:
                ui.action_error(exc)
    if done:
        st.markdown("**Payments in this session**")
        st.dataframe(pd.DataFrame([{"Payment": p["payment_id"], "Date": fmt.day(p["payment_date"]), "Vendor": p["legal_name"],
                                    "Amount": fmt.usd(p["amount"]), "To account ending": p["bank_last4"],
                                    "Documents": ", ".join(p["documents"]), "Entry": p["je_id"]} for p in done]),
                     hide_index=True, width="stretch")


def _reversals() -> None:
    s = state.session()
    with s.reader() as conn:
        posted = [d for d in queries.session_documents(conn) if d["status"] == "posted"]
    st.caption("A posted entry is never edited or deleted. A correction is a reversing entry that mirrors it; the "
               "invoice is then marked reversed and leaves the AP subledger.")
    if not state.can("reverse"):
        st.caption("Reversals are made by the Controller. Switch persona in the sidebar.")
    if not posted:
        st.caption("No posted, unpaid invoice from this session to reverse.")
        return
    options = {d["doc_id"]: f"{d['doc_id']} · {d['vendor']} · {fmt.usd(d['total'])}" for d in posted}
    doc_id = st.selectbox("Invoice", list(options), format_func=options.get)
    reason = st.text_input("Reason", key="rev_reason")
    if st.button("Reverse the posting", disabled=not state.can("reverse"), icon=":material/undo:"):
        try:
            je = s.reverse(doc_id, actor=state.actor(), reason=reason)
            st.toast(f"Reversed by {je}", icon=":material/undo:")
            st.rerun()
        except WorkflowError as exc:
            ui.action_error(exc)


def _periods() -> None:
    s = state.session()
    with s.reader() as conn:
        periods = queries.periods(conn)
        events = [dict(r) for r in conn.execute("SELECT * FROM period_events ORDER BY event_id DESC LIMIT 30")]
    st.dataframe(pd.DataFrame([{"Period": p["period"], "From": fmt.day(p["start_date"]), "To": fmt.day(p["end_date"]),
                                "Status": p["status"]} for p in periods]), hide_index=True, width="stretch")
    st.caption("Nothing posts into a closed period (database rule). An invoice dated in a closed period posts on the "
               "first day of the earliest open period (POL-CLOSE 1.3).")
    if not state.can("close_period"):
        st.caption("Periods are closed and reopened by the Controller.")
        return
    c1, c2 = st.columns(2)
    period = c1.selectbox("Period", [p["period"] for p in periods], index=len(periods) - 2)
    action = c2.segmented_control("Action", ["closed", "open"], default="closed",
                                  format_func=lambda v: "Close" if v == "closed" else "Reopen")
    reason = st.text_input("Reason", key="period_reason")
    if st.button("Apply", icon=":material/event_available:"):
        try:
            s.set_period(period, status=action, actor=state.actor(), reason=reason)
            st.toast(f"{period} is {action}", icon=":material/event_available:")
            st.rerun()
        except WorkflowError as exc:
            ui.action_error(exc)
    if events:
        st.caption("Recent period events: " + "; ".join(f"{e['period']} {e['action']} by {e['actor_name']}"
                                                        for e in events[:6]))


def render() -> None:
    env = state.environment()
    ui.header("Accounting", "Double-entry ledger: journal entries, general ledger, payments, reversals and periods")
    ui.notice(env.loaded.settings.app.demo_as_of)
    tabs = st.tabs(["Journal entries", "General ledger", "Trial balance", "Payments", "Reversals", "Periods"])
    for tab, part in zip(tabs, (_journal, _ledger, _trial_balance, _payments, _reversals, _periods)):
        with tab:
            part()
