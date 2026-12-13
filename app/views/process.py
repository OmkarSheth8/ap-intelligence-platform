"""Process Invoices: upload or pick invoices, then follow each one from extraction to the ledger on one page."""

from __future__ import annotations

import streamlit as st

from app import invoice, samples, state, ui
from apfi.extract.engine import intake_limits, plan_document
from apfi.extract.intake import intake_bytes
from apfi.security.spend import GuardChain
from apfi.ui_support import format as fmt
from apfi.ui_support import queries

AI_NOTICE = ("New uploads are read by an AI model (OpenAI, with storage off) when live AI is available; every value "
             "is checked against the document before use. Do not upload confidential or personal information.")


def _select(doc_id: str | None) -> None:
    if doc_id:
        st.session_state["process_doc"] = doc_id
        st.session_state.pop("process_doc_pick", None)


def _progress(status):
    def report(item, total):
        status.write(ui.md(f"{item.filename}: {ui.status_text(item.status) if item.status else item.extraction}"))
    return report


def _run_samples(names: list[str], *, again: bool = False) -> None:
    with st.status("Processing…", expanded=False) as status:
        results = samples.run(names, again=again, on_progress=_progress(status))
        status.update(label=f"Processed {fmt.plural(len(results), 'invoice')}", state="complete")
    _select(next((r.doc_id for r in results if r.doc_id), None) or samples.processed().get(names[0]))


def _run_uploads(payload: list[tuple[str, bytes]], paid: int) -> None:
    s, rt = state.session(), state.ai_runtime()
    live, _ = state.live_check("live_extractions", paid) if paid else (False, "not needed")
    with st.status("Processing…", expanded=False) as status:
        results = s.process_files(payload, actor=state.clerk(), origin="upload", mode="cache_first",
                                  allow_api=live, provider=rt.extraction if live else None,
                                  guard=GuardChain(rt.guard) if live else None, on_progress=_progress(status))
        status.update(label=f"Processed {fmt.plural(len(results), 'file')}", state="complete")
    state.usage().record("uploads", len(payload), ai=False)
    fresh = sum(r.source == "fresh_ai" for r in results)
    if fresh:
        state.usage().record("live_extractions", fresh)
    for r in results:
        if not r.doc_id or r.status == "extraction_failed":
            st.warning(ui.md(f"{r.filename}: {'; '.join(r.notes) or r.extraction}"), icon=":material/block:")
    _select(next((r.doc_id for r in results if r.doc_id), None))


def _upload() -> None:
    env = state.environment()
    limits = env.loaded.settings.extraction.limits
    left, right = st.columns([3, 2], gap="large")
    with left:
        files = st.file_uploader(f"Drag and drop invoices: PDF, Word (.docx) or Excel (.xlsx), up to "
                                 f"{limits.max_file_mb:g} MB and {limits.max_pages} pages each, "
                                 f"{limits.max_documents} at a time",
                                 type=["pdf", "docx", "xlsx"], accept_multiple_files=True, key="uploads")
        go = st.button("Process Invoices", type="primary", icon=":material/play_arrow:", key="process_go")
        st.caption(f":material/shield: {AI_NOTICE}")
    with right:
        names = list(samples.catalog())
        picked = st.multiselect("Or choose sample invoices", names, format_func=samples.label, key="sample_pick",
                                placeholder="Choose from 8 sample invoices")
        c1, c2 = st.columns(2)
        with c1:
            samples.download_button("process_download")
        valid = c2.button("Try a valid invoice", key="try_valid", icon=":material/task_alt:", width="stretch")
        c3, c4 = st.columns(2)
        problem = c3.button("Try a problem invoice", key="try_problem", icon=":material/error:", width="stretch")
        every = c4.button("All 8 samples", key="try_all", icon=":material/library_add:", width="stretch")
    payload, paid, problem_text = [], 0, None
    if files:
        files = files[: limits.max_documents]
        payload = [(f.name, f.getvalue()) for f in files]
        cache = state.session().cache()
        plan = [plan_document(env.setup, intake_bytes(n, d, intake_limits(env.loaded)), cache, mode="cache_first")
                for n, d in payload]
        paid = sum(p.needs_api for p in plan)
        for p in plan:
            if p.intake_status != "ok":
                st.caption(ui.md(f":material/block: {p.filename} will be refused: {p.intake_status}"))
        if paid:
            live, why = state.live_check("live_extractions", paid, take_slot=False)
            if not live:
                st.warning(ui.md(f"Live AI is not available ({why}): {fmt.plural(paid, 'new file')} cannot be read. "
                                 "Sample invoices work without it."), icon=":material/cloud_off:")
        problem_text = state.usage().check("uploads", len(payload), ai=False)
        if problem_text:
            st.warning(problem_text)
    if go and not (payload or picked):
        st.info("Drop a file, or choose a sample invoice first.", icon=":material/info:")
    elif go and not problem_text:
        if payload:
            _run_uploads(payload, paid)
        if picked:
            _run_samples(picked, again=True)
    if valid:
        _run_samples([samples.by_number(samples.VALID)])
    if problem:
        _run_samples([samples.by_number(samples.PROBLEM)])
    if every:
        _run_samples(list(samples.catalog()))


def render() -> None:
    ui.header("Process Invoices", "Upload an invoice, check what was extracted and validated, then approve and post.")
    pending = st.session_state.pop("pending_samples", None)
    if pending:
        _run_samples(pending)
    _upload()
    with state.session().reader() as conn:
        docs = queries.session_documents(conn)
    if not docs:
        ui.empty("Nothing processed yet. Drop an invoice above, or try a sample invoice.", icon=":material/upload_file:")
        return
    st.divider()
    ids = [d["doc_id"] for d in docs]
    current = st.session_state.get("process_doc")
    if current not in ids:
        current = ids[-1]
        st.session_state["process_doc"] = current
    if st.session_state.get("process_doc_pick") not in ids:
        st.session_state["process_doc_pick"] = current
    labels = {d["doc_id"]: f"{d['invoice_number'] or d['filename']} · {d['vendor'] or 'Unidentified vendor'} · "
                           f"{fmt.usd(d['total'])}" for d in docs}   # the status is shown below, always current
    st.selectbox(f"Invoices processed in this session ({len(docs)})", ids, format_func=labels.get,
                 key="process_doc_pick",
                 on_change=lambda: st.session_state.update(process_doc=st.session_state["process_doc_pick"]))
    invoice.show(st.session_state["process_doc"], key="process")
