"""Upload Invoices: the upload box; after processing, the batch's results and each invoice's details on the same page."""

from __future__ import annotations

import html
from decimal import Decimal

import streamlit as st

from app import batches, invoice, state, ui
from apfi.extract.engine import intake_limits, plan_document
from apfi.extract.intake import intake_bytes
from apfi.security.spend import GuardChain
from apfi.ui_support import format as fmt
from apfi.ui_support import queries

UNREAD = {"not_cached": "live AI extraction is not available, and no recorded extraction exists for this file",
          "not_authorized": "live AI extraction is not available, and no recorded extraction exists for this file",
          "ai_unavailable": "live AI extraction is not available right now",
          "budget_refused": "the AI usage limit for this demo has been reached"}


# ------------------------------------------------------------------------------------------- processing


def process(payload: list[tuple[str, bytes]]) -> dict:
    """Process the uploaded files as one batch with the backend (recorded extractions, or live AI when allowed)."""
    env, s, rt = state.environment(), state.session(), state.ai_runtime()
    cache = s.cache()
    plan = [plan_document(env.setup, intake_bytes(n, d, intake_limits(env.loaded)), cache, mode="cache_first")
            for n, d in payload]
    paid = sum(p.needs_api for p in plan)
    live, _ = state.live_check("live_extractions", paid) if paid else (False, "not needed")
    with st.spinner(f"Processing {fmt.plural(len(payload), 'invoice')}…"):
        results = s.process_files(payload, actor=state.clerk(), origin="upload", mode="cache_first",
                                  allow_api=live, provider=rt.extraction if live else None,
                                  guard=GuardChain(rt.guard) if live else None)
    state.usage().record("uploads", len(payload), ai=False)
    fresh = sum(r.source == "fresh_ai" for r in results)
    if fresh:
        state.usage().record("live_extractions", fresh)
    st.session_state.pop("detail_doc", None)
    return batches.record(results)


def _upload() -> None:
    env = state.environment()
    limits = env.loaded.settings.extraction.limits
    round_ = st.session_state.setdefault("upload_round", 0)
    with st.container(key="upload_box"):
        files = st.file_uploader("Upload your invoices", type=["pdf", "docx", "xlsx"], accept_multiple_files=True,
                                 key=f"uploads_{round_}", label_visibility="collapsed")
    if files:
        files = files[: limits.max_documents]
        payload = [(f.name, f.getvalue()) for f in files]
        cache = state.session().cache()
        plan = [plan_document(env.setup, intake_bytes(n, d, intake_limits(env.loaded)), cache, mode="cache_first")
                for n, d in payload]
        refused = [p for p in plan if p.intake_status != "ok"]
        for p in refused:
            st.caption(ui.md(f":material/block: {p.filename} cannot be processed: {p.intake_status}"))
        paid = sum(p.needs_api for p in plan)
        if paid:
            live, why = state.live_check("live_extractions", paid, take_slot=False)
            if not live:
                st.warning(ui.md(f"Live AI extraction is not available in this demo ({why}). "
                                 f"{fmt.plural(paid, 'file')} without a recorded extraction will not be read."),
                           icon=":material/cloud_off:")
        problem = state.usage().check("uploads", len(payload), ai=False)
        if problem:
            st.warning(problem)
        if st.button(f"Process Invoices ({len(payload)})", type="primary", icon=":material/play_arrow:",
                     key="process_go", disabled=bool(problem), width="stretch"):
            process(payload)
            st.session_state["upload_round"] = round_ + 1      # a fresh, empty upload box
            st.rerun()


# ------------------------------------------------------------------------------------------- results


def status_of(item: dict) -> tuple[str, bool]:
    """(plain status, flagged) of one file of a batch."""
    doc, f = item["doc"], item["file"]
    if doc is None:
        return "Not read", True
    flagged = bool(doc["failing"] or doc["review"] or doc["posting_hold"] or doc["payment_hold"]) \
        or doc["status"] in ("exception", "extraction_failed")
    label = ui.status_text(doc["status"])
    if doc["status"] in ("pending_approval", "approved") and flagged:
        label += " (with notes)"
    if doc["payment_hold"] and doc["status"] == "posted":
        label += " · payment on hold"
    return label, flagged


def category(doc_id: str) -> str:
    loaded = invoice.load(doc_id)
    return invoice.category_of(loaded[1]) if loaded else "—"


def _summary(items: list[dict], total: Decimal, missing: int) -> None:
    flagged = sum(status_of(i)[1] for i in items)
    ui.kpis([("Invoices processed", str(len(items)), "in this batch", "info"),
             ("Total extracted amount", fmt.usd(total),
              f"{fmt.plural(missing, 'file')} without an amount not included" if missing else "read from the invoices",
              ""),
             ("Valid", str(len(items) - flagged), "every check passed", "good"),
             ("Flagged", str(flagged), "a problem to resolve or review", "warn" if flagged else "")])


def _cell(col, text: str, *, num: bool = False) -> None:
    col.html(f'<div class="ap-cell{" num" if num else ""}">{html.escape(text)}</div>')


def results(batch: dict) -> None:
    with state.session().reader() as conn:
        docs = {d["doc_id"]: d for d in queries.session_documents(conn)}
    items = batches.documents(batch, docs)
    total, missing = batches.total(batch, docs)
    st.subheader(f"Results · {batches.when(batch)}", anchor=False)
    _summary(items, total, missing)
    widths = [1.3, 2.2, 1.1, 1.1, 1.8, 1.7, 1.1]
    head = st.columns(widths)
    for col, name in zip(head, ("Invoice number", "Vendor", "Invoice date", "Amount", "Expense category", "Status",
                                "")):
        col.html(f'<div class="ap-th">{name}</div>')
    for n, item in enumerate(items):
        doc, f = item["doc"], item["file"]
        st.html('<div class="ap-rule"></div>')
        row = st.columns(widths, vertical_alignment="center")
        label, _ = status_of(item)
        if doc is None:
            _cell(row[0], f["filename"])
            _cell(row[1], "—")
            _cell(row[2], "—")
            _cell(row[3], "—", num=True)
            _cell(row[4], "—")
            _cell(row[5], "Not read: " + UNREAD.get(f["extraction"], "; ".join(f["notes"]) or f["extraction"]))
            continue
        _cell(row[0], doc["invoice_number"] or doc["filename"] or doc["doc_id"])
        _cell(row[1], doc["vendor"] or "Not identified")
        _cell(row[2], fmt.day(doc["invoice_date"]) if doc["invoice_date"] else "—")
        _cell(row[3], fmt.usd(doc["total"]) if doc["total"] is not None else "Not read", num=True)
        _cell(row[4], category(doc["doc_id"]))
        _cell(row[5], label)
        if row[6].button("View Details", key=f"view_{batch['number']}_{n}", type="tertiary",
                         icon=":material/visibility:"):
            st.session_state["detail_doc"] = doc["doc_id"]
    if missing:
        st.caption(f"{fmt.plural(missing, 'file')} had no amount that could be read reliably and "
                   f"{'is' if missing == 1 else 'are'} not included in the total.")
    selected = st.session_state.get("detail_doc")
    if selected and selected in {i["doc"]["doc_id"] for i in items if i["doc"]}:
        st.divider()
        top = st.columns([6, 1])
        top[0].markdown("**Invoice details**")
        if top[1].button("Close", key="detail_close", icon=":material/close:", type="tertiary"):
            st.session_state.pop("detail_doc", None)
            st.rerun()
        invoice.show(selected, key="dash")


def render() -> None:
    st.html(f'<div class="ap-hero"><h1>{html.escape(ui.PRODUCT)}</h1><p>{html.escape(ui.TAGLINE)}</p></div>')
    _, mid, _ = st.columns([1, 3, 1])
    with mid:
        _upload()
        source = state.environment().loaded.settings.app.source_url
        link = (f'<br><a href="{html.escape(source, quote=True)}" target="_blank" rel="noopener noreferrer">'
                "Source code</a>" if source else "")       # AGPL-3.0 section 13: the source is offered to every user
        st.html('<div class="ap-under">Automatically extract, categorize and validate invoices, and update your '
                'accounting records.</div>'
                f'<div class="ap-disclaimer">{html.escape(ui.DISCLAIMER)}{link}</div>')
    batch = batches.latest()
    if batch is not None:
        results(batch)
