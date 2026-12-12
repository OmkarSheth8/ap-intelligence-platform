"""Vendor Management: the vendor master, each vendor's activity, and Treasury's bank-detail verification queue."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from app import state, ui
from apfi.ui_support import format as fmt
from apfi.ui_support import queries
from apfi.workflow.lifecycle import WorkflowError


def _verification_queue() -> None:
    s = state.session()
    with s.reader() as conn:
        queue = queries.payment_change_queue(conn)
    st.subheader("Bank-detail verification (Treasury)")
    st.caption("A request to change where payments go never changes the vendor master by itself. Treasury verifies "
               "it with the vendor through the contact details already on file (POL-VND 4). Until then the invoice "
               "may be approved and posted but is not paid.")
    if not queue:
        st.caption("No payment-detail change is waiting for verification.")
        return
    for item in queue:
        with st.container(border=True):
            st.markdown(ui.md(f"**{item['doc_id']}** · {item['legal_name']} · invoice {item['invoice_number']} · "
                              f"{fmt.usd(item['total'])} · {ui.status_text(item['status'])}"))
            st.caption(ui.md(f"{item['reason']} Account on file ends {item['bank_last4']}."))
            if not state.can("release_payment_hold"):
                st.caption("Only Treasury decides. Switch persona in the sidebar.")
                continue
            reason = st.text_input("How it was verified", key=f"ver_reason_{item['doc_id']}",
                                   placeholder="e.g. confirmed by phone at the number on file")
            new_last4 = st.text_input("New account ending (if verified)", max_chars=4,
                                      key=f"ver_last4_{item['doc_id']}")
            cols = st.columns(2)
            if cols[0].button("Verified: update the master and release", type="primary",
                              key=f"ver_yes_{item['doc_id']}", icon=":material/verified_user:"):
                try:
                    s.release_payment_hold(item["doc_id"], actor=state.actor(), verified=True, reason=reason,
                                           new_bank_last4=new_last4 or None)
                    st.toast("Verified; the vendor master records the change", icon=":material/verified_user:")
                    st.rerun()
                except WorkflowError as exc:
                    ui.action_error(exc)
            if cols[1].button("Not verified: pay to the account on file", key=f"ver_no_{item['doc_id']}",
                              icon=":material/gpp_bad:"):
                try:
                    s.release_payment_hold(item["doc_id"], actor=state.actor(), verified=False, reason=reason)
                    st.toast("Released to the account on file; the request was not applied", icon=":material/gpp_bad:")
                    st.rerun()
                except WorkflowError as exc:
                    ui.action_error(exc)


def render() -> None:
    env = state.environment()
    ui.header("Vendor Management", "Vendor master, activity and payment-detail verification")
    ui.notice(env.loaded.settings.app.demo_as_of)
    s = state.session()
    _verification_queue()
    st.divider()
    with s.reader() as conn:
        vendors = queries.vendors(conn)
    analysis = {v["vendor_id"]: v for v in s.vendor_analysis()}
    frame = pd.DataFrame([{"Vendor": v["legal_name"], "ID": v["vendor_id"], "Status": v["status"],
                           "Category": v["category"], "Terms": v["terms_text"], "Risk": v["risk"],
                           "Spend YTD": fmt.usd(analysis.get(v["vendor_id"], {}).get("spend")),
                           "Open balance": fmt.usd(analysis.get(v["vendor_id"], {}).get("open_balance")),
                           "Bank ending": v["bank_last4"], "PO required": "yes" if v["po_required"] else "no"}
                          for v in vendors])
    st.subheader("Vendor master")
    event = st.dataframe(frame, hide_index=True, width="stretch", on_select="rerun",
                         selection_mode="single-row", key="vendor_table")
    rows = event.selection.rows if event and event.selection else []
    if not rows:
        st.caption("Select a vendor to see its invoices, purchase orders, contracts and recorded changes.")
        return
    vendor = vendors[rows[0]]
    with s.reader() as conn:
        detail = queries.vendor_detail(conn, vendor["vendor_id"])
    st.subheader(vendor["legal_name"])
    st.caption(ui.md(f"{vendor['vendor_id']} · default account {vendor['default_account']} / "
                     f"{vendor['default_department']} · {vendor['terms_text']} · remit to "
                     f"{vendor['remit_lines'].replace(' | ', ', ')}"))
    t1, t2, t3, t4 = st.tabs(["Invoices", "Purchase orders", "Contracts", "Recorded changes"])
    with t1:
        st.dataframe(pd.DataFrame([{"Document": i["doc_id"], "Origin": i["origin"], "Invoice": i["invoice_number"],
                                    "Date": fmt.day(i["invoice_date"]), "Due": fmt.day(i["due_date"]),
                                    "Status": ui.status_text(i["status"]), "Total": fmt.usd(i["total"])}
                                   for i in detail["invoices"]]), hide_index=True, width="stretch")
    with t2:
        st.dataframe(pd.DataFrame([{"PO": p["po_number"], "Ordered": fmt.day(p["order_date"]), "Status": p["status"],
                                    "Department": p["department"], "Total": fmt.usd(p["total"])}
                                   for p in detail["purchase_orders"]]), hide_index=True, width="stretch")
    with t3:
        if detail["contracts"]:
            st.dataframe(pd.DataFrame([{"Contract": c["contract_id"], "Kind": c["kind"], "Description": c["description"],
                                        "From": fmt.day(c["start_date"]), "To": fmt.day(c["end_date"]),
                                        "Not to exceed": fmt.usd_cents(c["not_to_exceed_cents"]), "Status": c["status"]}
                                       for c in detail["contracts"]]), hide_index=True, width="stretch")
        else:
            st.caption("No contracts on file.")
    with t4:
        if detail["changes"]:
            st.dataframe(pd.DataFrame([{"Field": c["field"], "From": c["old_value"], "To": c["new_value"],
                                        "Reason": c["reason"], "By": f"{ui.role_label(c['actor_role'])} · {c['actor_name']}",
                                        "When": fmt.when(c["created_at"])} for c in detail["changes"]]),
                         hide_index=True, width="stretch")
        else:
            st.caption("No recorded changes.")
