"""Page parts shared by several pages: the document view, the controls list, journal-entry tables."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from app import state, ui
from apfi.controls.catalog import CATALOG
from apfi.ui_support import format as fmt
from apfi.ui_support import queries

SPEC = CATALOG


def document_bytes(detail: dict) -> tuple[bytes | None, str]:
    """The original file of a document of this session (a demo sample or the visitor's own upload)."""
    inv = detail["invoice"]
    env, s = state.environment(), state.session()
    if inv["origin"] == "sample":
        folder = env.loaded.path(env.loaded.settings.paths.samples_dir)
        path = folder / inv["filename"]
        if path.parent == folder and path.is_file():
            return path.read_bytes(), inv["file_format"] or "pdf"
    elif inv["origin"] == "upload":
        path = s.upload_path(inv["doc_id"])
        if path is not None:
            return path.read_bytes(), inv["file_format"] or "pdf"
    return None, inv["file_format"] or ""


def preview(detail: dict) -> None:
    data, kind = document_bytes(detail)
    if data is None:
        st.caption("The original file is not kept for this document.")
        return
    if kind == "pdf":
        from apfi.extract.pdf import page_count, render_page_png

        try:
            pages = page_count(data)
            for page in range(1, min(pages, 3) + 1):
                st.image(render_page_png(data, page, zoom=1.3), caption=f"Page {page} of {pages}",
                         width="stretch")
        except Exception:  # noqa: BLE001 - an unreadable file shows no preview
            st.caption("No preview: the file could not be rendered.")
    else:
        from apfi.extract.engine import intake_limits
        from apfi.extract.intake import intake_bytes

        intake = intake_bytes(detail["invoice"]["filename"], data, intake_limits(state.environment().loaded))
        if intake.ok:
            for page in intake.pages[:3]:
                st.code(page.text, language=None, wrap_lines=True)
        else:
            st.caption(ui.md(f"No preview: {intake.detail}"))


def extracted_fields(detail: dict) -> None:
    v = detail["verification"] or {}
    conf = v.get("confidence") or {}
    if conf:
        tone = {"HIGH": "green", "MEDIUM": "orange", "LOW": "red"}.get(conf.get("level"), "gray")
        st.badge(f"Confidence {conf.get('level')}", icon=":material/verified:", color=tone)
        for reason in conf.get("reasons", [])[:6]:
            st.caption(ui.md(f"• {reason}"))
    ext = detail["extraction"]
    if ext:
        st.caption(f"Source: {ext['source'] or '—'} · model {ext['model'] or '—'} · recorded "
                   f"{fmt.when(ext['created_at'])}")
    rows = [{"Field": g.get("name"), "Value": g.get("value"), "Page": g.get("page"), "Verified": g.get("status"),
             "Note": g.get("note") or ""} for g in v.get("grounding", [])]
    if rows:
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    arithmetic = [a for a in v.get("arithmetic", []) if a.get("status") != "not_applicable"]
    if arithmetic:
        st.markdown("**Arithmetic checks**")
        st.dataframe(pd.DataFrame([{"Check": a["name"], "Printed": a["printed"], "Calculated": a["derived"],
                                    "Result": a["status"]} for a in arithmetic]), hide_index=True,
                     width="stretch")
    for note in v.get("notes", []):
        st.caption(ui.md(note))


def controls(detail: dict, *, explain: bool = False) -> None:
    results = detail["controls"]
    if not results:
        st.caption("No validation recorded (the document was not readable, or is not a bill).")
        return
    flagged = [c for c in results if c["outcome"] in ("fail", "review")]
    st.caption(f"Validation {detail['validations']} · {len(results)} controls · "
               f"{sum(c['outcome'] == 'pass' for c in results)} passed · {len(flagged)} to look at")
    for c in flagged:
        with st.container(border=True):
            top = st.columns([5, 2])
            top[0].markdown(f"**{c['control_id']} · {c['name']}**")
            with top[1]:
                ui.outcome_badge(c["outcome"])
            effect = ("Blocks posting and payment" if c["blocks_posting"] and c["blocks_payment"] else
                      "Blocks posting" if c["blocks_posting"] else "Blocks payment only" if c["blocks_payment"]
                      else "For review")
            st.caption(f"{effect} · severity {c['severity']} · policy {c['policy_ref']}"
                       + (f" · route: {ui.role_label(c['route'])}" if c["route"] else ""))
            st.write(ui.md(c["explanation"]))
            if c["resolution"]:
                st.markdown(ui.md(f"**Resolution:** {c['resolution']}"))
            ev = c["evidence"] or {}
            if ev.get("expected") or ev.get("actual"):
                st.caption(ui.md(f"Expected: {ev.get('expected', '—')} · Actual: {ev.get('actual', '—')} · "
                                 f"Source: {ev.get('source', '—')}"))
            if explain:
                explain_button(detail["invoice"]["doc_id"], c["control_id"])
    with st.expander("All controls"):
        st.dataframe(pd.DataFrame([{"Control": c["control_id"], "Name": c["name"],
                                    "Outcome": ui.OUTCOME.get(c["outcome"], (c["outcome"],))[0],
                                    "Blocks posting": bool(c["blocks_posting"]),
                                    "Blocks payment": bool(c["blocks_payment"]), "Policy": c["policy_ref"]}
                                   for c in results]), hide_index=True, width="stretch")


def explain_button(doc_id: str, control_id: str) -> None:
    key = f"explain_{doc_id}_{control_id}"
    live_ai = state.ai_runtime().live
    label = "Explain with AI" if live_ai else "Explain (from the records, no AI)"
    if st.button(label, key=key, icon=":material/smart_toy:" if live_ai else ":material/article:",
                 help=None if live_ai else "Live AI is off: the explanation is assembled from the control's "
                                           "evidence and the policy, with the same sources."):
        live, why = state.live_check("ai_explanations")
        with st.spinner("Explaining…"), state.session().reader() as conn:
            answer = state.assistant().explain(doc_id, control_id, conn, live=live)
        if live:
            state.usage().record("ai_explanations")
        state.log_ai("explanation", answer)
        st.session_state[key + "_answer"] = (answer, why)
    if key + "_answer" in st.session_state:
        answer, why = st.session_state[key + "_answer"]
        with st.container(border=True):
            st.caption(":material/bolt: Live AI explanation" if answer.mode == "live" else
                       f":material/cloud_off: Explained without AI ({why})")
            st.markdown(ui.md(answer.text))
            if answer.sources:
                st.caption("Sources: " + "; ".join(s.citation for s in answer.sources))
            for note in answer.notes:
                st.caption(ui.md(f":material/warning: {note}"))


def journal_table(lines: list[dict]) -> None:
    st.dataframe(pd.DataFrame([{"Account": f"{ln['account']} {ln['account_name']}", "Department": ln["department"] or "",
                                "Debit": fmt.usd(ln["debit"]) if ln["debit"] else "",
                                "Credit": fmt.usd(ln["credit"]) if ln["credit"] else "", "Memo": ln["memo"]}
                               for ln in lines]), hide_index=True, width="stretch")


def accounting(detail: dict) -> None:
    if not detail["entries"]:
        st.caption("No journal entry: a document with a posting hold produces none until it is resolved.")
    for e in detail["entries"]:
        st.markdown(ui.md(f"**{e['je_id']}** · {e['status']} · {e['source']} · dated {fmt.day(e['entry_date'])} · "
                          f"period {e['period']}"))
        journal_table(e["lines"])
        if e["status"] == "draft":
            st.caption("Draft: built at validation and rebuilt whenever the document is validated again. It is posted "
                       "only after approval.")
    if detail["lines"]:
        st.markdown("**Invoice lines and coding**")
        st.dataframe(pd.DataFrame([{"Line": ln["line_no"], "Description": ln["description"],
                                    "Amount": fmt.usd_cents(ln["amount_cents"]), "Category": ln["category"],
                                    "Account": ln["account"] or "", "Department": ln["department"] or "",
                                    "PO line": f"{ln['po_number']} / {ln['po_line']}" if ln["po_number"] else ""}
                                   for ln in detail["lines"]]), hide_index=True, width="stretch")
    for p in detail["payments"]:
        st.caption(ui.md(f"Paid in {p['payment_id']} on {fmt.day(p['payment_date'])}: {fmt.usd_cents(p['applied_cents'])} "
                         f"(simulated, to the account ending {p['bank_last4']})"))


def audit(detail: dict) -> None:
    rows = [{"When": fmt.when(a["at"]), "Who": f"{ui.role_label(a['actor_role'])} · {a['actor_name']}",
             "Action": a["action"], "Detail": ", ".join(f"{k}: {v}" for k, v in a["detail"].items()
                                                         if v not in (None, "", [], {}))[:300]}
            for a in detail["audit"]]
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    for c in detail["corrections"]:
        st.caption(ui.md(f"Correction of {c['field']}: {c['old_value'] or '—'} → {c['new_value']} by "
                         f"{c['actor_name']} ({c['reason']}; evidence: {c['evidence']})"))


def document_view(doc_id: str, *, explain: bool = True) -> dict | None:
    with state.session().reader() as conn:
        detail = queries.document_detail(conn, doc_id)
    if detail is None:
        ui.empty(f"No document {doc_id} in this session.")
        return None
    inv = detail["invoice"]
    held_payment = any(h["kind"] == "payment" and h["status"] == "active" for h in detail["holds"])
    head = st.columns([4, 2])
    head[0].subheader(f"{doc_id} · {detail['vendor'] or inv['vendor_name_printed'] or 'Unidentified vendor'}")
    with head[1]:
        ui.status_badge(inv["status"])
        if held_payment:
            st.badge("Payment hold", icon=":material/money_off:", color="red")
    st.caption(ui.md(f"Invoice {inv['invoice_number'] or '—'} · dated {fmt.day(inv['invoice_date'])} · due "
                     f"{fmt.day(inv['due_date'])} · total {fmt.usd_cents(inv['total_cents'])} · "
                     f"{inv['file_format'] or ''} {inv['origin']} file {inv['filename']}"))
    ui.stepper(inv["status"], held=held_payment)
    tabs = st.tabs(["Controls", "Extracted data", "Accounting", "Document", "Audit trail"])
    with tabs[0]:
        controls(detail, explain=explain)
    with tabs[1]:
        extracted_fields(detail)
    with tabs[2]:
        accounting(detail)
    with tabs[3]:
        preview(detail)
    with tabs[4]:
        audit(detail)
    return detail
