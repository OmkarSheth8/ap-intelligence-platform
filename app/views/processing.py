"""Invoice Processing: load the demo invoices or upload documents, follow each through the workflow."""

from __future__ import annotations

import json

import pandas as pd
import streamlit as st

from app import components, nav, state, ui
from apfi.extract.engine import intake_limits, plan_document
from apfi.extract.intake import intake_bytes
from apfi.security.spend import GuardChain
from apfi.ui_support import format as fmt
from apfi.ui_support import queries

AI_NOTICE = ("Uploaded documents that have not been processed before are read by an AI model (OpenAI Responses "
             "API, with response storage turned off) when live AI is available. Its output is verified against the "
             "document's own text before anything is used; accounting decisions are made by fixed rules, never by "
             "the AI. Do not upload confidential or personal information.")


def _catalog() -> dict[str, dict]:
    env = state.environment()
    path = env.loaded.path(env.loaded.settings.paths.samples_dir) / "catalog.json"
    return {s["file"]: s for s in json.loads(path.read_text(encoding="utf-8"))["samples"]}


def _show_results(results) -> None:
    rows = [{"File": r.filename, "Document": r.doc_id or "not registered", "Extraction": r.extraction,
             "Source": {"recorded": "recorded (replay)", "fresh_ai": "live AI", "session_cache": "this session"}.get(
                 r.source or "", r.source or "—"), "Status": ui.status_text(r.status),
             "Notes": "; ".join(r.notes)[:200]} for r in results]
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")


def _samples() -> None:
    catalog = _catalog()
    with state.session().reader() as conn:
        done = {d["filename"] for d in queries.session_documents(conn) if d["origin"] == "sample"}
    st.write("Eight invoices designed to exercise the controls: each replays a recorded AI extraction "
             "(no cost) and then runs through the same validation as an upload.")
    names = list(catalog)
    chosen = st.multiselect("Demo invoices", names, default=[n for n in names if n not in done],
                            format_func=lambda n: f"#{catalog[n]['number']} {catalog[n]['title']} ({catalog[n]['format'].upper()})")
    if done:
        st.caption(f"{fmt.plural(len(done), 'sample')} already processed in this session; processing one again "
                   "shows the duplicate control at work (CTL-06, identical file).")
    if st.button("Process selected invoices", type="primary", disabled=not chosen or not state.can("process"),
                 icon=":material/play_arrow:"):
        with st.status("Processing…", expanded=True) as status:
            def progress(item, total):
                status.write(ui.md(f"{item.filename}: {item.extraction} → {ui.status_text(item.status)}"))
            results = state.session().process_samples(chosen, actor=state.actor(), mode="cache_only",
                                                      on_progress=progress)
            status.update(label=f"Processed {fmt.plural(len(results), 'document')}", state="complete")
        st.session_state["last_results"] = results
    if not state.can("process"):
        st.caption("Switch to the AP Clerk persona to process invoices.")


def _upload() -> None:
    env = state.environment()
    limits = env.loaded.settings.extraction.limits
    st.info(AI_NOTICE, icon=":material/shield:")
    files = st.file_uploader(f"PDF, Word (.docx) or Excel (.xlsx) · up to {limits.max_file_mb:g} MB and "
                             f"{limits.max_pages} pages each · {limits.max_documents} files per batch",
                             type=["pdf", "docx", "xlsx"], accept_multiple_files=True)
    if not files:
        return
    files = files[: limits.max_documents]
    payload = [(f.name, f.getvalue()) for f in files]
    s = state.session()
    cache = s.cache()
    plan = [plan_document(env.setup, intake_bytes(n, d, intake_limits(env.loaded)), cache, mode="cache_first")
            for n, d in payload]
    paid = sum(p.needs_api for p in plan)
    refused = [p for p in plan if p.intake_status != "ok"]
    st.caption(f"{fmt.plural(len(payload), 'file')} · {paid} need(s) live AI · "
               f"{len(payload) - paid - len(refused)} already known · {len(refused)} refused at intake")
    for p in refused:
        st.caption(ui.md(f":material/block: {p.filename}: {p.intake_status}"))
    live, why = (state.live_check("live_extractions", paid, take_slot=False) if paid else (False, "not needed"))
    if paid and not live:
        st.warning(ui.md(f"Live AI is not available ({why}). Files that need it will be listed but not processed."),
                   icon=":material/cloud_off:")
    usage_problem = state.usage().check("uploads", len(payload), ai=False)
    if usage_problem:
        st.warning(usage_problem)
    if st.button("Process uploaded files", type="primary", icon=":material/play_arrow:",
                 disabled=bool(usage_problem) or not state.can("upload")):
        rt = state.ai_runtime()
        if paid and live:
            live, why = state.live_check("live_extractions", paid)
        with st.status("Processing…", expanded=True) as status:
            def progress(item, total):
                status.write(ui.md(f"{item.filename}: {item.extraction} → {ui.status_text(item.status)}"))
            results = s.process_files(payload, actor=state.actor(), origin="upload", mode="cache_first",
                                      allow_api=live, provider=rt.extraction if live else None,
                                      guard=GuardChain(rt.guard) if live else None, on_progress=progress)
            status.update(label=f"Processed {fmt.plural(len(results), 'file')}", state="complete")
        state.usage().record("uploads", len(payload), ai=False)
        fresh = sum(r.source == "fresh_ai" for r in results)
        if fresh:
            state.usage().record("live_extractions", fresh)
        st.session_state["last_results"] = results
    if not state.can("upload"):
        st.caption("Switch to the AP Clerk persona to upload documents.")


def _next_steps(docs: list[dict]) -> None:
    """What a first-time visitor can do next, from the session's own documents."""
    exceptions = sum(d["status"] == "exception" for d in docs)
    pending = sum(d["status"] == "pending_approval" for d in docs)
    with st.container(border=True, key="card_next"):
        st.markdown("**What next**")
        st.caption(ui.md(f"{fmt.plural(exceptions, 'document')} with exceptions to resolve · "
                         f"{fmt.plural(pending, 'invoice')} awaiting approval. Select a row below to see a document's "
                         "controls, coding and journal entry, or follow the guided demo."))
        c1, c2, c3 = st.columns(3)
        if c1.button("Resolve exceptions", icon=":material/assignment_late:", disabled=not exceptions,
                     key="next_exceptions"):
            nav.go("exceptions")
        if c2.button("Approve invoices", icon=":material/approval:", disabled=not pending, key="next_approvals"):
            nav.go("approvals")
        if c3.button("Guided demo", icon=":material/menu_book:", key="next_guide"):
            nav.go("about")


def render() -> None:
    env = state.environment()
    ui.header("Invoice Processing", "Upload → extraction → normalization → vendor → classification → validation")
    ui.notice(env.loaded.settings.app.demo_as_of)
    tab_samples, tab_upload = st.tabs(["Demo invoices", "Upload documents"])
    with tab_samples:
        _samples()
    with tab_upload:
        _upload()
    with state.session().reader() as conn:
        docs = queries.session_documents(conn)
    if docs:
        _next_steps(docs)
    if st.session_state.get("last_results"):
        st.subheader("Last batch")
        _show_results(st.session_state["last_results"])

    st.subheader("Documents in this session")
    if not docs:
        ui.empty("Nothing processed yet.")
        return
    frame = pd.DataFrame([{"Document": d["doc_id"], "Vendor": d["vendor"] or "—", "Invoice": d["invoice_number"] or "—",
                           "Total": fmt.usd(d["total"]), "Status": ui.status_text(d["status"]),
                           "Blocking controls": ", ".join(d["failing"]) or "—",
                           "Confidence": d["confidence"] or "—", "File": d["filename"]} for d in docs])
    event = st.dataframe(frame, hide_index=True, width="stretch", on_select="rerun",
                         selection_mode="single-row", key="proc_table")
    rows = event.selection.rows if event and event.selection else []
    if rows:
        st.session_state["selected_doc"] = docs[rows[0]]["doc_id"]
    selected = st.session_state.get("selected_doc")
    if selected and any(d["doc_id"] == selected for d in docs):
        st.divider()
        components.document_view(selected)
    else:
        st.caption("Select a row to see the document, its controls, its journal entry and its audit trail.")
