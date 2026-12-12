"""Approval Center: approvals by authority and limit, segregation of duties, then posting to the ledger."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from app import components, state, ui
from apfi.ui_support import format as fmt
from apfi.ui_support import queries
from apfi.workflow.lifecycle import AUTHORITY, WorkflowError


def _approve(doc: dict) -> None:
    s, p = state.session(), state.persona()
    doc_id = doc["doc_id"]
    required = doc["approver"]
    allowed = p["role"] in AUTHORITY.get(required or "", ())
    st.markdown(ui.md(f"**Required approver:** {ui.role_label(required)} (or a higher authority) · amount "
                      f"{fmt.usd(doc['total'])}"))
    if doc["payment_hold"]:
        st.warning("A payment hold is active (bank details to verify). Approval and posting may proceed; payment "
                   "waits for Treasury (POL-AP 15).", icon=":material/money_off:")
    if not allowed:
        st.caption(f"The {ui.role_label(p['role'])} cannot approve this invoice. Switch persona in the sidebar.")
    comment = st.text_input("Comment (optional)", key=f"appr_comment_{doc_id}")
    cols = st.columns(2)
    if cols[0].button("Approve (simulated)", type="primary", key=f"appr_{doc_id}", disabled=not allowed,
                      icon=":material/check:"):
        try:
            s.approve(doc_id, actor=state.actor(), comment=comment)
            st.toast(f"{doc_id} approved by the {ui.role_label(p['role'])}", icon=":material/task_alt:")
            st.rerun()
        except WorkflowError as exc:
            ui.action_error(exc)
    if cols[1].button("Reject", key=f"appr_rej_{doc_id}", disabled=not state.can("reject_with_reason"),
                      icon=":material/cancel:"):
        try:
            s.reject(doc_id, actor=state.actor(), reason=comment or "Rejected at approval")
            st.toast(f"{doc_id} rejected", icon=":material/cancel:")
            st.rerun()
        except WorkflowError as exc:
            ui.action_error(exc)


def _post(doc: dict) -> None:
    s = state.session()
    doc_id = doc["doc_id"]
    st.write("Approved. Posting creates the journal entry in the general ledger: the AP liability and the expense, "
             "inventory clearing or asset, in the first open period on or after the invoice date.")
    if not state.can("post"):
        st.caption("Posting is done by the AP Manager or the Controller. Switch persona in the sidebar.")
    if st.button("Post to the ledger", type="primary", key=f"post_{doc_id}", disabled=not state.can("post"),
                 icon=":material/account_balance:"):
        try:
            je = s.post(doc_id, actor=state.actor())
            st.toast(f"Posted as {je}", icon=":material/account_balance:")
            st.rerun()
        except WorkflowError as exc:
            ui.action_error(exc)


def render() -> None:
    env = state.environment()
    ui.header("Approval Center", "Approvals follow the approval matrix; nobody approves their own correction")
    ui.notice(env.loaded.settings.app.demo_as_of)
    with state.session().reader() as conn:
        docs = [d for d in queries.session_documents(conn) if d["status"] in ("pending_approval", "approved")]
        matrix = [dict(r) for r in conn.execute("SELECT * FROM approval_matrix ORDER BY level, min_cents")]
    with st.expander("Approval matrix (POL-APM)"):
        st.dataframe(pd.DataFrame([{"Level": m["level"], "Approver": ui.role_label(m["role"]),
                                    "From": fmt.usd_cents(m["min_cents"]),
                                    "Up to": fmt.usd_cents(m["max_cents"]) if m["max_cents"] is not None else "no limit",
                                    "Applies to": m["applies_to"], "Note": m["note"]} for m in matrix]),
                     hide_index=True, width="stretch")
    if not docs:
        ui.empty("Nothing awaits approval or posting. Resolve exceptions or process invoices first.")
        return
    p = state.persona()
    mine = [d for d in docs if (d["status"] == "pending_approval" and p["role"] in AUTHORITY.get(d["approver"] or "", ()))
            or (d["status"] == "approved" and "post" in p["permissions"])]
    only_mine = st.toggle(f"Only what the {ui.role_label(p['role'])} can act on", value=bool(mine))
    shown = mine if only_mine else docs
    if not shown:
        ui.empty(f"Nothing for the {ui.role_label(p['role'])}. Switch persona in the sidebar.")
        return
    frame = pd.DataFrame([{"Document": d["doc_id"], "Vendor": d["vendor"], "Invoice": d["invoice_number"],
                           "Total": fmt.usd(d["total"]), "Status": ui.status_text(d["status"]),
                           "Approver": ui.role_label(d["approver"]), "Payment hold": "yes" if d["payment_hold"] else "",
                           "To review": ", ".join(d["review"]) or "—"} for d in shown])
    event = st.dataframe(frame, hide_index=True, width="stretch", on_select="rerun",
                         selection_mode="single-row", key="appr_table")
    ids = [d["doc_id"] for d in shown]
    rows = event.selection.rows if event and event.selection else []
    if rows:
        st.session_state["selected_doc"] = ids[rows[0]]
    selected = st.session_state.get("selected_doc")
    if selected not in ids:
        selected = ids[0]
    st.divider()
    left, right = st.columns([3, 2], gap="large")
    with left:
        components.document_view(selected)
    with right:
        doc = next(d for d in shown if d["doc_id"] == selected)
        with st.container(border=True, key="card_approve"):
            st.subheader("Decision")
            if doc["status"] == "pending_approval":
                _approve(doc)
            else:
                _post(doc)
            st.caption("Approvals are simulated: they demonstrate the control flow and are recorded in the audit "
                       "trail with the persona's role and name.")
