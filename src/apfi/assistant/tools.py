"""The assistant's read-only tools: predefined, parameterized queries over a ``mode=ro`` connection.

The model never writes SQL and never chooses a table; it is given the records these functions return. Every
argument is validated (document IDs by pattern, limits by range) and passed as a bound parameter. Each tool
returns ``Record`` objects: a title, masked plain text (what the model sees and what an offline answer is built
from), the amounts it contains (for the answer's amount check) and the structured data.
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from apfi.assistant.index import KnowledgeIndex
from apfi.assistant.safety import amounts as amounts_in
from apfi.assistant.safety import mask
from apfi.controls.catalog import CATALOG
from apfi.money import from_cents
from apfi.reporting import statements as st
from apfi.text import core_number, normalize_document_number
from apfi.ui_support.format import day, usd

DOC_ID = re.compile(r"\bDOC-(?:S-\d{4}|\d{6})\b", re.IGNORECASE)
_LATEST = "(SELECT MAX(run_id) FROM validation_runs WHERE doc_id = ?)"


@dataclass
class Record:
    kind: str                       # invoice | controls | journal | coding | summary | list | policy | master
    title: str
    text: str
    citation: str
    amounts: set[Decimal] = field(default_factory=set)
    data: dict = field(default_factory=dict)
    source_id: str = ""             # S1, S2... assigned when the records are assembled


def _amt(cents) -> Decimal | None:
    return None if cents is None else from_cents(cents)


def _row(conn, sql, args=()) -> sqlite3.Row | None:
    return conn.execute(sql, args).fetchone()


# ------------------------------------------------------------------------------------------- invoices


def find_documents(conn: sqlite3.Connection, text: str, *, limit: int = 3) -> list[str]:
    """Documents a question names: by document ID, or by a printed invoice number of this session or history."""
    found = [m.upper() for m in DOC_ID.findall(text or "")]
    for token in re.findall(r"[A-Za-z0-9][A-Za-z0-9\-/]{3,24}", text or ""):
        if not any(ch.isdigit() for ch in token) or DOC_ID.fullmatch(token):
            continue
        normalized = normalize_document_number(token)
        core = core_number(normalized)
        # This session's documents first: by number, then by core number ("NOS-10458" finds a resubmitted
        # "10458"); history last.
        for row in conn.execute("SELECT doc_id FROM invoices WHERE (normalized_number = ? OR (core_number = ? AND "
                                "origin <> 'history')) ORDER BY origin = 'history', doc_id DESC LIMIT 3",
                                (normalized, core)):
            found.append(row[0])
    return list(dict.fromkeys(found))[:limit]


def invoice(conn: sqlite3.Connection, doc_id: str) -> list[Record]:
    """A document's header, its holds and approvals, the controls that failed or need review, and its entry."""
    if not DOC_ID.fullmatch(doc_id or ""):
        return []
    inv = _row(conn, "SELECT i.*, v.legal_name FROM invoices i LEFT JOIN vendors v USING (vendor_id) "
                     "WHERE i.doc_id = ?", (doc_id,))
    if inv is None:
        return []
    holds = conn.execute("SELECT kind, control_id, reason, status, released_by_role, release_reason FROM holds "
                         "WHERE doc_id = ? ORDER BY hold_id", (doc_id,)).fetchall()
    approvals = conn.execute("SELECT role, name, decision, amount_cents, created_at FROM approvals WHERE doc_id = ?",
                             (doc_id,)).fetchall()
    vendor = inv["legal_name"] or (f"unidentified vendor (printed: {mask(inv['vendor_name_printed'], 80)})"
                                   if inv["vendor_name_printed"] else "unidentified vendor")
    total = _amt(inv["total_cents"])
    lines = [f"Document {doc_id} ({inv['doc_type'] or 'document'}, {inv['origin']}): {vendor}, invoice "
             f"{inv['invoice_number'] or 'number not read'}, dated {day(inv['invoice_date'])}, due "
             f"{day(inv['due_date'])}, total {usd(total)}. Status: {inv['status']}."]
    if inv["po_number"] or inv["contract_id"]:
        lines.append(f"References: PO {inv['po_number'] or 'none'}, contract {inv['contract_id'] or 'none'}.")
    if inv["posting_period"]:
        lines.append(f"Posting period: {inv['posting_period']}.")
    for h in holds:
        lines.append(f"{h['kind'].capitalize()} hold ({h['control_id']}), {h['status']}: {mask(h['reason'], 300)}"
                     + (f" Released by {h['released_by_role']}: {mask(h['release_reason'], 200)}"
                        if h["status"] == "released" else ""))
    for a in approvals:
        lines.append(f"Approval: {a['decision']} by the {a['role'].replace('_', ' ')} ({a['name']}) for "
                     f"{usd(_amt(a['amount_cents']))} on {day(a['created_at'])}.")
    amounts = {abs(x) for x in (total, _amt(inv["subtotal_cents"]), _amt(inv["tax_cents"])) if x is not None}
    amounts |= {abs(_amt(a["amount_cents"])) for a in approvals if a["amount_cents"] is not None}
    records = [Record("invoice", f"Document {doc_id}", "\n".join(lines), f"Invoice record {doc_id}", amounts,
                      {"doc_id": doc_id, "status": inv["status"], "vendor": vendor, "total": total,
                       "invoice_number": inv["invoice_number"]})]
    controls = conn.execute(f"SELECT control_id, name, outcome, explanation, resolution, blocks_posting, "
                            f"blocks_payment, route, policy_ref, evidence_json FROM control_results WHERE doc_id = ? "
                            f"AND run_id = {_LATEST} ORDER BY control_id", (doc_id, doc_id)).fetchall()
    flagged = [c for c in controls if c["outcome"] in ("fail", "review")]
    if controls:
        text = [f"Latest validation of {doc_id}: {len(controls)} controls ran; "
                f"{sum(c['outcome'] == 'pass' for c in controls)} passed."]
        for c in flagged:
            effect = ("blocks posting and payment" if c["blocks_posting"] and c["blocks_payment"] else
                      "blocks posting" if c["blocks_posting"] else "blocks payment" if c["blocks_payment"] else
                      "for review")
            text.append(f"{c['control_id']} {c['name']}: {c['outcome']} ({effect}; policy {c['policy_ref']}). "
                        f"{mask(c['explanation'], 600)} Resolution: {mask(c['resolution'], 300) or 'none recorded'}")
        if not flagged:
            text.append("No control failed or needs review.")
        control_amounts = set()
        for c in flagged:
            control_amounts |= amounts_in(c["explanation"] or "")
        records.append(Record("controls", f"Controls for {doc_id}", "\n".join(text),
                              f"Control results {doc_id}", control_amounts,
                              {"flagged": [dict(c) for c in flagged], "count": len(controls)}))
    records.extend(journal(conn, doc_id))
    return records


def journal(conn: sqlite3.Connection, doc_id: str) -> list[Record]:
    """The document's journal entries (posted, draft or reversing) with each line's account and effect."""
    entries = conn.execute("SELECT * FROM journal_entries WHERE doc_id = ? OR reverses_je_id IN "
                           "(SELECT je_id FROM journal_entries WHERE doc_id = ?) ORDER BY je_id",
                           (doc_id, doc_id)).fetchall()
    out = []
    for e in entries:
        if e["status"] == "discarded":
            continue
        lines = conn.execute("SELECT l.*, a.name AS account_name, a.type FROM journal_lines l JOIN accounts a "
                             "USING (account) WHERE je_id = ? ORDER BY line_no", (e["je_id"],)).fetchall()
        text = [f"Journal entry {e['je_id']} ({e['status']}, {e['source']}, dated {day(e['entry_date'])}, period "
                f"{e['period']}): {mask(e['description'], 200)}"]
        amounts = set()
        for ln in lines:
            debit, credit = _amt(ln["debit_cents"]), _amt(ln["credit_cents"])
            side, value = ("debit", debit) if debit else ("credit", credit)
            amounts.add(value)
            text.append(f"  {side} {ln['account']} {ln['account_name']} ({ln['type']})"
                        f"{' dept ' + ln['department'] if ln['department'] else ''}: {usd(value)}")
        out.append(Record("journal", f"Journal entry {e['je_id']}", "\n".join(text), f"Journal entry {e['je_id']}",
                          amounts, {"je_id": e["je_id"], "status": e["status"], "doc_id": doc_id,
                                    "lines": [dict(x) for x in lines]}))
    return out


def classification(conn: sqlite3.Connection, doc_id: str) -> list[Record]:
    """How a document was coded and why (CTL-16 evidence and its invoice lines)."""
    if not DOC_ID.fullmatch(doc_id or ""):
        return []
    row = _row(conn, f"SELECT outcome, explanation, evidence_json FROM control_results WHERE doc_id = ? AND "
                     f"control_id = 'CTL-16' AND run_id = {_LATEST}", (doc_id, doc_id))
    lines = conn.execute("SELECT line_no, description, amount_cents, category, account, department, po_number, "
                         "po_line FROM invoice_lines WHERE doc_id = ? ORDER BY line_no", (doc_id,)).fetchall()
    if row is None and not lines:
        return []
    text = []
    evidence = json.loads(row["evidence_json"]) if row and row["evidence_json"] else {}
    if row:
        text.append(f"Coding control CTL-16: {row['outcome']}. {mask(row['explanation'], 500)}")
    for t in evidence.get("treatments", []) or []:
        text.append(f"Treatment: {mask(t, 300)}")
    for s in evidence.get("suggestions", []) or []:
        text.append(f"Suggestion (needs a person's confirmation): account {s.get('account')}, department "
                    f"{s.get('department')}: {mask(s.get('rationale'), 200)}")
    amounts = set()
    for ln in lines:
        value = _amt(ln["amount_cents"])
        if value is not None:
            amounts.add(abs(value))
        text.append(f"Line {ln['line_no']}: {mask(ln['description'], 120)}, {usd(value)}, category {ln['category']}, "
                    f"coded {ln['account'] or 'not coded'}{'/' + ln['department'] if ln['department'] else ''}"
                    + (f", PO {ln['po_number']} line {ln['po_line']}" if ln["po_number"] else ""))
    return [Record("coding", f"Coding of {doc_id}", "\n".join(text), f"Coding rationale {doc_id}", amounts,
                   {"evidence": evidence, "doc_id": doc_id})]


# ------------------------------------------------------------------------------------------- lists and summaries

LIST_STATUSES = ("received", "extracted", "extraction_failed", "exception", "pending_approval", "approved",
                 "posted", "paid", "applied", "rejected", "duplicate", "reversed")


def _failing(control: str) -> str:
    spec = CATALOG.get(control)
    return f"failing {control} {spec.name}" if spec else f"failing {control}"


def list_documents(conn: sqlite3.Connection, *, status: str | None = None, hold: str | None = None,
                   control: str | None = None, limit: int = 15) -> list[Record]:
    """This session's documents, filtered by status, active hold kind (posting/payment) or failing control."""
    limit = max(1, min(int(limit), 30))
    where, args = ["i.origin <> 'history'"], []
    if status in LIST_STATUSES:
        where.append("i.status = ?")
        args.append(status)
    if hold in ("posting", "payment"):
        where.append("EXISTS (SELECT 1 FROM holds h WHERE h.doc_id = i.doc_id AND h.status = 'active' AND h.kind = ?)")
        args.append(hold)
    if control and re.fullmatch(r"CTL-\d{2}", control):
        where.append(f"EXISTS (SELECT 1 FROM control_results c WHERE c.doc_id = i.doc_id AND c.control_id = ? AND "
                     f"c.outcome = 'fail' AND c.run_id = (SELECT MAX(run_id) FROM validation_runs WHERE doc_id = "
                     f"i.doc_id))")
        args.append(control)
    rows = conn.execute(f"SELECT i.doc_id, i.status, i.invoice_number, i.total_cents, i.due_date, "
                        f"COALESCE(v.legal_name, i.vendor_name_printed) AS vendor, "
                        f"(SELECT GROUP_CONCAT(c.control_id || ' ' || c.name, '; ') FROM control_results c "
                        f"WHERE c.doc_id = i.doc_id AND c.outcome = 'fail' AND c.run_id = (SELECT MAX(run_id) FROM "
                        f"validation_runs WHERE doc_id = i.doc_id)) AS failing, (SELECT GROUP_CONCAT(h.kind || ' (' || "
                        f"h.control_id || ')', ', ') FROM holds h WHERE h.doc_id = i.doc_id AND h.status = 'active') "
                        f"AS holds FROM invoices i LEFT JOIN vendors v "
                        f"USING (vendor_id) WHERE {' AND '.join(where)} ORDER BY i.doc_id LIMIT ?",
                        (*args, limit)).fetchall()
    described = ", ".join(x for x in (f"status {status}" if status in LIST_STATUSES else "",
                                      f"on {hold} hold" if hold in ("posting", "payment") else "",
                                      _failing(control) if control else "") if x) or "all"
    if not rows:
        text = f"No documents in this session match ({described})."
    else:
        text = f"Documents in this session ({described}), {len(rows)} shown:\n" + "\n".join(
            f"  {r['doc_id']}: {mask(r['vendor'], 60) or 'unidentified vendor'}, invoice {r['invoice_number'] or '—'}, "
            f"{usd(_amt(r['total_cents']))}, {r['status']}, due {day(r['due_date'])}"
            + (f"; failing checks: {r['failing']}" if r["failing"] else "")
            + (f"; active holds: {r['holds']}" if r["holds"] else "") for r in rows)
    # each list cites its own filter: records are deduplicated by citation, so two lists (or a list and the
    # session overview) must never share one
    return [Record("list", "Document list", text, f"Document register (this session, {described})",
                   {abs(_amt(r["total_cents"])) for r in rows if r["total_cents"] is not None},
                   {"rows": [dict(r) for r in rows], "filter": described})]


PLAIN_STATUS = {"exception": "needs attention", "extraction_failed": "not readable", "pending_approval":
                "ready to approve", "approved": "approved, not yet posted", "posted": "posted, unpaid", "paid": "paid",
                "applied": "credit applied", "rejected": "rejected", "duplicate": "rejected as duplicate",
                "reversed": "reversed", "received": "received", "extracted": "extracted"}


def session_overview(conn: sqlite3.Connection) -> list[Record]:
    """What this session has processed: documents, the extracted total (amounts that could not be read are
    counted, never guessed), how many were flagged, what is posted and what is still owed."""
    rows = conn.execute(
        "SELECT i.doc_id, i.status, i.total_cents, EXISTS (SELECT 1 FROM control_results c WHERE c.doc_id = i.doc_id "
        "AND c.outcome IN ('fail', 'review') AND c.run_id = (SELECT MAX(run_id) FROM validation_runs "
        "WHERE doc_id = i.doc_id)) AS flagged FROM invoices i WHERE i.origin <> 'history' ORDER BY i.doc_id"
    ).fetchall()
    if not rows:
        return [Record("overview", "Session overview", "No invoices have been processed in this session yet, so "
                       "there are no invoice records, journal entries or balances to report.",
                       "Document register (this session)", set(), {"documents": 0})]
    known = [r["total_cents"] for r in rows if r["total_cents"] is not None]
    total = _amt(sum(known))
    unread = len(rows) - len(known)
    flagged = sum(1 for r in rows if r["flagged"] or r["status"] in ("exception", "extraction_failed"))
    posted = [r for r in rows if r["status"] in ("posted", "paid", "applied")]
    posted_total = _amt(sum(r["total_cents"] or 0 for r in posted))
    owed = sum((i.amount for i in st.open_items(conn)), Decimal("0"))
    by_status: dict[str, int] = {}
    for r in rows:
        by_status[r["status"]] = by_status.get(r["status"], 0) + 1
    text = [f"This session has processed {len(rows)} document(s); the extracted invoice amounts total {usd(total)}"
            + (f" ({unread} document(s) without a readable amount are not included)" if unread else "") + ".",
            f"{flagged} flagged with a problem to resolve or review; {len(rows) - flagged} passed every check.",
            "By status: " + "; ".join(f"{PLAIN_STATUS.get(k, k)} {n}" for k, n in sorted(by_status.items())) + ".",
            f"Posted to the ledger: {len(posted)} invoice(s), {usd(posted_total)}. Owed to vendors (posted and "
            f"unpaid): {usd(owed)}."]
    return [Record("overview", "Session overview", "\n".join(text), "Document register (this session)",
                   {abs(x) for x in (total, posted_total, owed) if x is not None},
                   {"documents": len(rows), "total": total, "flagged": flagged, "owed": owed})]


def recent_journal(conn: sqlite3.Connection, *, limit: int = 2) -> list[Record]:
    """The latest posted invoice entries of this session (for "explain this journal entry" without a document)."""
    docs = [r[0] for r in conn.execute(
        "SELECT doc_id FROM journal_entries WHERE status = 'posted' AND doc_id IS NOT NULL "
        "ORDER BY posted_at DESC, je_id DESC LIMIT ?", (max(1, min(int(limit), 5)),))]
    out: list[Record] = []
    for doc in dict.fromkeys(docs):
        out.extend(journal(conn, doc))
    return out


def ap_summary(conn: sqlite3.Connection, as_of: date) -> list[Record]:
    aging = st.ap_aging(conn, as_of)
    pipeline = st.pipeline(conn)
    holds = conn.execute("SELECT kind, COUNT(*) FROM holds WHERE status = 'active' GROUP BY kind").fetchall()
    text = [f"Accounts payable as of {day(as_of)}: open posted invoices total {usd(aging.total)} "
            f"({len(aging.items)} items)."]
    text.append("Aging: " + "; ".join(f"{name} {usd(v)}" for name, v in aging.buckets.items()) + ".")
    if pipeline:
        text.append("This session's documents by status: " + "; ".join(
            f"{p['status']} {p['documents']} ({usd(_amt(p['cents']))})" for p in pipeline) + ".")
    else:
        text.append("No documents have been processed in this session yet.")
    if holds:
        text.append("Active holds: " + "; ".join(f"{k} {n}" for k, n in holds) + ".")
    amounts = {aging.total, *aging.buckets.values(), *(_amt(p["cents"]) for p in pipeline)}
    return [Record("summary", "AP summary", "\n".join(text), f"AP aging and pipeline as of {as_of.isoformat()}",
                   {abs(a) for a in amounts if a is not None}, {"aging": aging, "pipeline": pipeline})]


def vendor_balances(conn: sqlite3.Connection, *, limit: int = 10) -> list[Record]:
    limit = max(1, min(int(limit), 25))
    totals: dict[str, Decimal] = {}
    counts: dict[str, int] = {}
    for item in st.open_items(conn):
        totals[item.vendor_name] = totals.get(item.vendor_name, Decimal("0")) + item.amount
        counts[item.vendor_name] = counts.get(item.vendor_name, 0) + 1
    ranked = sorted(totals.items(), key=lambda kv: -kv[1])[:limit]
    text = "Open AP by vendor (posted, unpaid), largest first:\n" + "\n".join(
        f"  {name}: {usd(amount)} ({counts[name]} open)" for name, amount in ranked) if ranked else "No open AP."
    return [Record("summary", "Open AP by vendor", text, "AP subledger by vendor", {abs(v) for _, v in ranked},
                   {"rows": ranked})]


def po_discrepancies(conn: sqlite3.Connection) -> list[Record]:
    rows = conn.execute(
        "SELECT c.doc_id, c.control_id, c.name, c.explanation, i.invoice_number, i.po_number FROM control_results c "
        "JOIN invoices i USING (doc_id) WHERE c.control_id IN ('CTL-09', 'CTL-10', 'CTL-11', 'CTL-12') "
        "AND c.outcome = 'fail' AND c.run_id = (SELECT MAX(run_id) FROM validation_runs WHERE doc_id = c.doc_id) "
        "ORDER BY c.doc_id, c.control_id").fetchall()
    if not rows:
        text = "No purchase-order discrepancies in this session's latest validations."
    else:
        text = "Purchase-order discrepancies (latest validation of each document):\n" + "\n".join(
            f"  {r['doc_id']} invoice {r['invoice_number'] or '—'} (PO {r['po_number'] or 'none'}), {r['control_id']} "
            f"{r['name']}: {mask(r['explanation'], 400)}" for r in rows)
    return [Record("list", "PO discrepancies", text, "Match controls CTL-09 to CTL-12 (this session)",
                   set().union(*(amounts_in(r["explanation"] or "") for r in rows)) if rows else set(),
                   {"rows": [dict(r) for r in rows]})]


# ------------------------------------------------------------------------------------------- knowledge


def knowledge(index: KnowledgeIndex, query: str, *, k: int = 4, doc_types=None, entities=None,
              query_vector=None, mode: str = "hybrid") -> list[Record]:

    out = []
    for hit in index.search(query, k=k, doc_types=doc_types, entities=entities, query_vector=query_vector,
                            mode=mode):
        c = hit.chunk
        out.append(Record("policy" if c.doc_type == "policy" else "master", c.citation, c.text, c.citation,
                          amounts_in(c.text), {"chunk_id": c.chunk_id, "doc_type": c.doc_type,
                                               "lexical_rank": hit.lexical_rank, "vector_rank": hit.vector_rank}))
    return out
