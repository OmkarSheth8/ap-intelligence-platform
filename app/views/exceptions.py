"""Exception Management: why each held document is held, AI explanations, corrections, revalidation, rejection."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from app import components, state, ui
from apfi.reference.lookups import Reference
from apfi.ui_support import format as fmt
from apfi.ui_support import queries
from apfi.workflow.lifecycle import CORRECTABLE, WorkflowError, recommended_action

FIELD_LABELS = {"po_number": "Purchase order number", "contract_id": "Contract or engagement",
                "department": "Department", "vendor_id": "Vendor (among ambiguous candidates)",
                "account": "Account and department (confirm coding)"}
ACTIONS = {"reject_duplicate": "Reject as a duplicate", "manual_review": "Review the document by hand",
           "hold_suspicious_content": "Hold: suspicious content", "hold_vendor": "Hold until the vendor is onboarded",
           "reject_request_correction": "Reject and ask the vendor for a corrected invoice",
           "hold_currency": "Hold: currency not supported", "hold_until_corrected": "Add the missing reference",
           "hold_purchase_order": "Resolve the purchase order", "hold_match_exception": "Resolve the PO mismatch",
           "hold_balance_exceeded": "Resolve the PO or contract balance",
           "hold_needs_po_or_contract": "Obtain a PO or contract", "confirm_coding": "Confirm the coding",
           "hold_period": "Resolve the posting period", "hold": "Resolve the hold",
           "approve_and_post": "Ready for approval", "approve_and_post_payment_hold": "Ready for approval (payment held)"}


def _options(doc: dict, field: str) -> list[str]:
    with state.session().reader() as conn:
        ref = Reference(conn)
        if field == "department":
            return sorted(ref.departments())
        if field == "account":
            return sorted(f"{a}" for a in ref.accounts())
        if not doc.get("vendor_id"):
            return []
        detail = queries.vendor_detail(conn, doc["vendor_id"])
    if field == "po_number":
        return [p["po_number"] for p in detail["purchase_orders"] if p["status"] == "open"]
    if field == "contract_id":
        return [c["contract_id"] for c in detail["contracts"] if c["status"] == "active"]
    return []


def _actions(doc: dict) -> None:
    s = state.session()
    doc_id = doc["doc_id"]
    ev = s.evaluation(doc_id)
    action = recommended_action(ev.results)
    st.markdown(ui.md(f"**Recommended next step:** {ACTIONS.get(action, action)}"))
    tab_fix, tab_reject = st.tabs(["Correct and revalidate", "Reject"])
    with tab_fix:
        if not state.can("correct"):
            st.caption("Corrections are made by the AP Clerk. Switch persona in the sidebar.")
        st.caption("A correction changes a reference, never an amount (POL-AP 4.3). It is recorded with its reason "
                   "and evidence, the document is validated again, and the person who corrected it cannot approve it.")
        field = st.selectbox("What to correct", CORRECTABLE, format_func=FIELD_LABELS.get, key=f"fix_field_{doc_id}")
        options = _options(doc, field)
        department = None
        if options:
            value = st.selectbox("New value", options, key=f"fix_value_{doc_id}_{field}")
        else:
            value = st.text_input("New value", key=f"fix_text_{doc_id}_{field}")
        if field == "account":
            department = st.selectbox("Department", _options(doc, "department"), key=f"fix_dept_{doc_id}")
        reason = st.text_input("Reason", key=f"fix_reason_{doc_id}", placeholder="e.g. PO omitted by the vendor")
        evidence = st.text_area("Evidence", key=f"fix_evidence_{doc_id}", height=70,
                                placeholder="e.g. the only open PO for these items, quantities and prices match")
        cols = st.columns(2)
        if cols[0].button("Apply correction", type="primary", key=f"fix_go_{doc_id}", disabled=not state.can("correct"),
                          icon=":material/edit:"):
            try:
                result = s.correct(doc_id, field=field, value=str(value or ""), reason=reason, evidence=evidence,
                                   actor=state.actor(), department=department)
                st.toast(f"Corrected and validated again: {ui.status_text(result.status)}", icon=":material/check:")
                st.rerun()
            except WorkflowError as exc:
                ui.action_error(exc)
        if cols[1].button("Validate again", key=f"reval_{doc_id}", icon=":material/refresh:",
                          disabled=not state.can("process")):
            result = s.revalidate(doc_id)
            st.toast(f"Validated again: {ui.status_text(result.status)}", icon=":material/refresh:")
            st.rerun()
    with tab_reject:
        if not state.can("reject_with_reason"):
            st.caption("Rejection is done by the AP Clerk, AP Manager, Controller or CFO.")
        is_dup = "CTL-06" in doc["failing"]
        reason = st.text_input("Reason for rejection", key=f"rej_reason_{doc_id}",
                               value="Resubmission of an invoice already processed" if is_dup else "")
        duplicate = st.checkbox("Confirmed duplicate", value=is_dup, key=f"rej_dup_{doc_id}", disabled=not is_dup)
        if st.button("Reject document", key=f"rej_go_{doc_id}", icon=":material/cancel:",
                     disabled=not state.can("reject_with_reason")):
            try:
                s.reject(doc_id, actor=state.actor(), reason=reason, duplicate=duplicate)
                st.toast(f"{doc_id} rejected", icon=":material/cancel:")
                st.rerun()
            except WorkflowError as exc:
                ui.action_error(exc)


def render() -> None:
    env = state.environment()
    ui.header("Exception Management", "Every held document with its root cause, evidence and resolution")
    ui.notice(env.loaded.settings.app.demo_as_of)
    with state.session().reader() as conn:
        docs = [d for d in queries.session_documents(conn) if d["status"] in ("exception", "extraction_failed")]
    if not docs:
        ui.empty("No exceptions in this session. Process the demo invoices on **Invoice Processing** to see the "
                 "controls at work.", icon=":material/task_alt:")
        return
    ui.kpis([("Open exceptions", fmt.count(len(docs)), "documents held from posting", "bad"),
             ("Value held", fmt.usd(sum((d["total"] or 0 for d in docs), 0)), "printed totals", "warn"),
             ("Payment holds", fmt.count(sum(d["payment_hold"] for d in docs)), "bank-detail checks pending", ""),
             ("Not readable", fmt.count(sum(d["status"] == "extraction_failed" for d in docs)), "refused at intake", "")])
    frame = pd.DataFrame([{"Document": d["doc_id"], "Vendor": d["vendor"] or "—", "Invoice": d["invoice_number"] or "—",
                           "Total": fmt.usd(d["total"]), "Root cause": ", ".join(d["failing"]) or d["status"],
                           "To review": ", ".join(d["review"]) or "—"} for d in docs])
    event = st.dataframe(frame, hide_index=True, width="stretch", on_select="rerun",
                         selection_mode="single-row", key="exc_table")
    rows = event.selection.rows if event and event.selection else []
    ids = [d["doc_id"] for d in docs]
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
        doc = next(d for d in docs if d["doc_id"] == selected)
        with st.container(border=True, key="card_actions"):
            st.subheader("Resolve")
            if doc["status"] == "extraction_failed":
                st.write("This file could not be read safely (see the Extracted data tab). Ask the vendor for a "
                         "text-based PDF, Word or Excel invoice without macros or encryption.")
            else:
                _actions(doc)
