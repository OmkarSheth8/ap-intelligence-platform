"""The processing history of this browser session: one batch per click of Process Invoices.

A batch remembers when it ran and which documents it produced; every figure shown for it (count, total, status,
entries) is read again from the session's ledger, so it is always current and never typed in. The list lives in
``st.session_state``: it survives reruns and page changes, and a new browser session starts with none.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

import streamlit as st

KEY = "batches"


def record(results) -> dict:
    """Remember one processing run (a list of ``ProcessedDocument``)."""
    history = st.session_state.setdefault(KEY, [])
    batch = {"number": len(history) + 1, "at": datetime.now(timezone.utc),
             "files": [{"filename": r.filename, "doc_id": r.doc_id, "extraction": r.extraction,
                        "status": r.status, "notes": list(r.notes)} for r in results]}
    history.append(batch)
    return batch


def all_batches() -> list[dict]:
    return list(st.session_state.get(KEY, []))


def latest() -> dict | None:
    history = st.session_state.get(KEY, [])
    return history[-1] if history else None


def documents(batch: dict, docs_by_id: dict[str, dict]) -> list[dict]:
    """The batch's documents as they are now (a file that produced no document is kept, with its reason)."""
    out = []
    for f in batch["files"]:
        doc = docs_by_id.get(f["doc_id"]) if f["doc_id"] else None
        out.append({"file": f, "doc": doc})
    return out


def total(batch: dict, docs_by_id: dict[str, dict]) -> tuple[Decimal, int]:
    """The sum of the amounts read from the batch's documents, and how many had no amount (never guessed)."""
    amount, missing = Decimal("0"), 0
    for item in documents(batch, docs_by_id):
        value = item["doc"]["total"] if item["doc"] else None
        if value is None:
            missing += 1
        else:
            amount += value
    return amount, missing


def when(batch: dict) -> str:
    """The batch's time in the visitor's own time zone when the browser reports it, otherwise in UTC."""
    at = batch["at"]
    zone = None
    try:
        from zoneinfo import ZoneInfo

        name = getattr(st.context, "timezone", None)
        zone = ZoneInfo(name) if name else None
    except Exception:  # noqa: BLE001 - an unknown zone falls back to UTC
        zone = None
    local = at.astimezone(zone) if zone else at
    text = local.strftime("%b %d, %I:%M %p").replace(" 0", " ")
    return text if zone else text + " UTC"
