"""Invoice Records: the processing history of this session, one row per batch, each opened inline."""

from __future__ import annotations

import html

import streamlit as st

from app import batches, invoice, state, ui
from app.views.upload import category, problem, status_of
from apfi.ui_support import format as fmt
from apfi.ui_support import queries

POSTING = {"posted": "Posted", "paid": "Posted and paid", "applied": "Posted (credit applied)",
           "reversed": "Posted, then reversed"}


def _posting(doc: dict | None) -> str:
    if doc is None:
        return "—"
    return POSTING.get(doc["status"], "Not posted")


def _batch(batch: dict, docs: dict[str, dict]) -> None:
    items = batches.documents(batch, docs)
    total, missing = batches.total(batch, docs)
    rows = []
    for item in items:
        doc, f = item["doc"], item["file"]
        label, flagged = status_of(item)
        failure = problem(f) if doc is None or doc["status"] == "extraction_failed" else None
        rows.append({"Invoice": (doc["invoice_number"] if doc else None) or f["filename"],
                     "Vendor": (doc["vendor"] if doc else None) or "—",
                     "Amount": fmt.usd(doc["total"]) if doc and doc["total"] is not None else "Not read",
                     "Category": category(doc["doc_id"]) if doc else "—",
                     "Validation": failure[1] if failure else "Flagged" if flagged else "Passed",
                     "Status": label, "Posting": _posting(doc)})
    ui.table(rows)
    if missing:
        st.caption(f"{fmt.plural(missing, 'file')} without a reliably read amount {'is' if missing == 1 else 'are'} "
                   "not included in the batch total.")
    for item in items:
        doc = item["doc"]
        if doc is None:
            continue
        title = f"{doc['invoice_number'] or doc['filename']} · {doc['vendor'] or 'Vendor not identified'} · " \
                f"{fmt.usd(doc['total']) if doc['total'] is not None else 'amount not read'}"
        with st.expander(ui.md(title)):
            invoice.summary(doc["doc_id"])


def render() -> None:
    ui.header("Invoice Records", "Processing history · Current session")
    history = batches.all_batches()
    if not history:
        ui.empty("No invoices have been processed yet.")
        return
    with state.session().reader() as conn:
        docs = {d["doc_id"]: d for d in queries.session_documents(conn)}
    widths = [2.2, 1, 1.4, 1]
    head = st.columns(widths)
    for col, name in zip(head, ("Date & Time", "Invoices", "Total Amount", "Details")):
        col.html(f'<div class="ap-th">{name}</div>')
    opened = st.session_state.get("open_batch")
    for batch in reversed(history):
        total, missing = batches.total(batch, docs)
        st.html('<div class="ap-rule"></div>')
        row = st.columns(widths, vertical_alignment="center")
        row[0].html(f'<div class="ap-cell">{html.escape(batches.when(batch))}</div>')
        row[1].html(f'<div class="ap-cell num">{len(batch["files"])}</div>')
        row[2].html(f'<div class="ap-cell num">{html.escape(fmt.usd(total))}{" *" if missing else ""}</div>')
        is_open = opened == batch["number"]
        if row[3].button("Hide" if is_open else "View", key=f"batch_{batch['number']}", type="tertiary",
                         icon=":material/expand_less:" if is_open else ":material/expand_more:"):
            st.session_state["open_batch"] = None if is_open else batch["number"]
            st.rerun()
        if is_open:
            with st.container(border=True):
                _batch(batch, docs)
    if any(batches.total(b, docs)[1] for b in history):
        st.caption("* Excludes documents whose amount could not be read reliably.")
