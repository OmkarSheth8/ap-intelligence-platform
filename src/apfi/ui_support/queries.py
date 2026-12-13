"""Read-only views of a session ledger for the pages. Every function takes a read-only connection and returns
plain dicts and lists; nothing here decides or changes anything."""

from __future__ import annotations

import json
import sqlite3
from datetime import date, timedelta
from decimal import Decimal

from apfi.controls.catalog import CATALOG
from apfi.money import from_cents
from apfi.reporting import statements as st

LATEST = "(SELECT MAX(run_id) FROM validation_runs v WHERE v.doc_id = {alias}.doc_id)"
ROLE_LABELS = {"ap_clerk": "AP Clerk", "ap_manager": "AP Manager", "department_head": "Department Head",
               "controller": "Controller", "cfo": "CFO", "treasury": "Treasury"}


def _cents(value) -> Decimal | None:
    return None if value is None else from_cents(value)


def personas(conn: sqlite3.Connection) -> list[dict]:
    return [{"role": r["role"], "name": r["name"], "title": r["title"],
             "limit": _cents(r["approval_limit_cents"]), "permissions": tuple(r["permissions"].split(";"))}
            for r in conn.execute("SELECT * FROM personas ORDER BY rowid")]


def session_documents(conn: sqlite3.Connection) -> list[dict]:
    """Every document of this session with its holds, failing controls and required approver."""
    rows = conn.execute(
        "SELECT i.*, COALESCE(v.legal_name, i.vendor_name_printed) AS vendor, "
        "EXISTS (SELECT 1 FROM holds h WHERE h.doc_id = i.doc_id AND h.status = 'active' AND h.kind = 'posting') "
        "AS posting_hold, EXISTS (SELECT 1 FROM holds h WHERE h.doc_id = i.doc_id AND h.status = 'active' AND "
        "h.kind = 'payment') AS payment_hold FROM invoices i LEFT JOIN vendors v USING (vendor_id) "
        "WHERE i.origin <> 'history' ORDER BY i.doc_id").fetchall()
    failing: dict[str, list[str]] = {}
    review: dict[str, list[str]] = {}
    route: dict[str, str] = {}
    for r in conn.execute(f"SELECT c.doc_id, c.control_id, c.outcome, c.route, c.blocks_posting, c.blocks_payment "
                          f"FROM control_results c WHERE c.run_id = {LATEST.format(alias='c')}"):
        if r["outcome"] == "fail" and (r["blocks_posting"] or r["blocks_payment"]):
            failing.setdefault(r["doc_id"], []).append(r["control_id"])
        elif r["outcome"] in ("review", "fail"):
            review.setdefault(r["doc_id"], []).append(r["control_id"])
        if r["control_id"] == "CTL-14" and r["outcome"] == "pass" and r["route"]:
            route[r["doc_id"]] = r["route"]
    out = []
    for r in rows:
        out.append({"doc_id": r["doc_id"], "filename": r["filename"], "origin": r["origin"], "doc_type": r["doc_type"],
                    "status": r["status"], "vendor": r["vendor"], "vendor_id": r["vendor_id"],
                    "invoice_number": r["invoice_number"], "invoice_date": r["invoice_date"],
                    "due_date": r["due_date"], "total": _cents(r["total_cents"]), "po_number": r["po_number"],
                    "department": r["department"], "confidence": r["confidence"],
                    "source": r["extraction_source"], "posting_hold": bool(r["posting_hold"]),
                    "payment_hold": bool(r["payment_hold"]), "failing": failing.get(r["doc_id"], []),
                    "review": review.get(r["doc_id"], []), "approver": route.get(r["doc_id"]),
                    "received_at": r["received_at"]})
    return out


def invoice_records(conn: sqlite3.Connection) -> list[dict]:
    """Every invoice in the books, the session's own and the seeded history, newest first, each with the account
    of its largest coded line (its expense category) and its active holds."""
    coded = {r["doc_id"]: (r["account"], r["name"]) for r in conn.execute(
        "SELECT l.doc_id, l.account, a.name FROM invoice_lines l JOIN accounts a USING (account) "
        "WHERE l.line_no = (SELECT l2.line_no FROM invoice_lines l2 WHERE l2.doc_id = l.doc_id AND l2.account IS NOT "
        "NULL ORDER BY ABS(l2.amount_cents) DESC, l2.line_no LIMIT 1)")}
    session = {d["doc_id"]: d for d in session_documents(conn)}
    holds: dict[str, set[str]] = {}
    for r in conn.execute("SELECT doc_id, kind FROM holds WHERE status = 'active'"):
        holds.setdefault(r["doc_id"], set()).add(r["kind"])
    out = []
    for r in conn.execute("SELECT i.doc_id, i.origin, i.doc_type, i.status, i.vendor_id, i.invoice_number, "
                          "i.invoice_date, i.due_date, i.total_cents, i.received_at, "
                          "COALESCE(v.legal_name, i.vendor_name_printed) AS vendor FROM invoices i "
                          "LEFT JOIN vendors v USING (vendor_id)"):
        base = session.get(r["doc_id"]) or {"failing": [], "review": [], "approver": None}
        account, name = coded.get(r["doc_id"], (None, None))
        out.append({"doc_id": r["doc_id"], "origin": r["origin"], "doc_type": r["doc_type"], "status": r["status"],
                    "vendor": r["vendor"], "vendor_id": r["vendor_id"], "invoice_number": r["invoice_number"],
                    "invoice_date": r["invoice_date"], "due_date": r["due_date"], "total": _cents(r["total_cents"]),
                    "account": account, "account_name": name, "received_at": r["received_at"],
                    "posting_hold": "posting" in holds.get(r["doc_id"], ()),
                    "payment_hold": "payment" in holds.get(r["doc_id"], ()),
                    "failing": base["failing"], "review": base["review"], "approver": base["approver"]})
    out.sort(key=lambda d: (d["origin"] != "history", d["received_at"] or "", d["invoice_date"] or "", d["doc_id"]),
             reverse=True)
    return out


def account_names(conn: sqlite3.Connection) -> dict[str, str]:
    return {r["account"]: r["name"] for r in conn.execute("SELECT account, name FROM accounts")}


def spend_by_account(conn: sqlite3.Connection, *, start: date, end: date, ap_account: str) -> list[dict]:
    """What posted vendor invoices were charged to, by account, in a date range: the net debit of every line
    except the payable itself (expense, inventory clearing, prepaid, asset)."""
    return [{"account": r["account"], "name": r["name"], "amount": _cents(r["net"])} for r in conn.execute(
        "SELECT l.account, a.name, SUM(l.debit_cents - l.credit_cents) AS net FROM journal_lines l "
        "JOIN journal_entries e USING (je_id) JOIN accounts a USING (account) WHERE e.status = 'posted' AND "
        "e.source IN ('ap_invoice', 'ap_credit') AND e.entry_date BETWEEN ? AND ? AND l.account <> ? "
        "GROUP BY l.account HAVING net > 0 ORDER BY net DESC", (start.isoformat(), end.isoformat(), ap_account))]


def document_detail(conn: sqlite3.Connection, doc_id: str) -> dict | None:
    inv = conn.execute("SELECT i.*, v.legal_name FROM invoices i LEFT JOIN vendors v USING (vendor_id) "
                       "WHERE doc_id = ?", (doc_id,)).fetchone()
    if inv is None:
        return None
    ext = conn.execute("SELECT * FROM extractions WHERE doc_id = ? ORDER BY extraction_row DESC LIMIT 1",
                       (doc_id,)).fetchone()
    record = json.loads(ext["record_json"]) if ext and ext["record_json"] not in (None, "{}") else None
    verification = json.loads(ext["verification_json"]) if ext and ext["verification_json"] else {}
    run = conn.execute("SELECT MAX(run_id) FROM validation_runs WHERE doc_id = ?", (doc_id,)).fetchone()[0]
    controls = [dict(r) | {"evidence": json.loads(r["evidence_json"] or "{}")} for r in conn.execute(
        "SELECT * FROM control_results WHERE doc_id = ? AND run_id = ? ORDER BY control_id", (doc_id, run))]
    entries = []
    for e in conn.execute("SELECT * FROM journal_entries WHERE doc_id = ? OR reverses_je_id IN (SELECT je_id FROM "
                          "journal_entries WHERE doc_id = ?) ORDER BY je_id", (doc_id, doc_id)):
        entries.append(dict(e) | {"lines": journal_lines(conn, e["je_id"])})
    return {
        "invoice": dict(inv), "vendor": inv["legal_name"], "extraction": dict(ext) if ext else None,
        "record": record, "verification": verification, "controls": controls, "run_id": run,
        "lines": [dict(r) for r in conn.execute("SELECT * FROM invoice_lines WHERE doc_id = ? ORDER BY line_no",
                                                (doc_id,))],
        "holds": [dict(r) for r in conn.execute("SELECT * FROM holds WHERE doc_id = ? ORDER BY hold_id", (doc_id,))],
        "approvals": [dict(r) for r in conn.execute("SELECT * FROM approvals WHERE doc_id = ?", (doc_id,))],
        "corrections": [dict(r) for r in conn.execute("SELECT * FROM corrections WHERE doc_id = ? "
                                                      "ORDER BY correction_id", (doc_id,))],
        "entries": entries,
        "payments": [dict(r) for r in conn.execute(
            "SELECT p.*, a.amount_cents AS applied_cents FROM payment_allocations a JOIN payments p USING "
            "(payment_id) WHERE a.doc_id = ?", (doc_id,))],
        "audit": audit_log(conn, entity_id=doc_id),
        "validations": conn.execute("SELECT COUNT(*) FROM validation_runs WHERE doc_id = ?", (doc_id,)).fetchone()[0],
    }


def journal_lines(conn: sqlite3.Connection, je_id: str) -> list[dict]:
    return [dict(r) | {"debit": _cents(r["debit_cents"]), "credit": _cents(r["credit_cents"])} for r in conn.execute(
        "SELECT l.*, a.name AS account_name, a.type FROM journal_lines l JOIN accounts a USING (account) "
        "WHERE je_id = ? ORDER BY line_no", (je_id,))]


def audit_log(conn: sqlite3.Connection, *, entity_id: str | None = None, session_only: bool = True,
              limit: int = 300) -> list[dict]:
    where, args = [], []
    if entity_id:
        where.append("entity_id = ?")
        args.append(entity_id)
    if session_only:
        where.append("actor_name <> 'History import'")
    sql = "SELECT * FROM audit_log" + (" WHERE " + " AND ".join(where) if where else "") + \
          " ORDER BY event_id DESC LIMIT ?"
    return [dict(r) | {"detail": json.loads(r["detail_json"] or "{}")} for r in conn.execute(sql, (*args, limit))]


def control_matrix(conn: sqlite3.Connection) -> tuple[list[str], list[dict]]:
    ids = list(CATALOG)
    by_doc: dict[str, dict] = {}
    for r in conn.execute(f"SELECT c.doc_id, c.control_id, c.outcome FROM control_results c "
                          f"WHERE c.run_id = {LATEST.format(alias='c')}"):
        by_doc.setdefault(r["doc_id"], {"doc_id": r["doc_id"]})[r["control_id"]] = r["outcome"]
    return ids, [by_doc[k] for k in sorted(by_doc)]


def journal_entries(conn: sqlite3.Connection, *, source: str | None = None, status: str | None = None,
                    period: str | None = None, session_only: bool = False, limit: int = 300) -> list[dict]:
    where, args = [], []
    for column, value in (("source", source), ("status", status), ("period", period)):
        if value:
            where.append(f"e.{column} = ?")
            args.append(value)
    if session_only:
        where.append("e.je_id LIKE 'JE-S-%'")
    sql = ("SELECT e.*, COALESCE(SUM(l.debit_cents), 0) AS debit_cents FROM journal_entries e LEFT JOIN journal_lines l "
           "USING (je_id)" + (" WHERE " + " AND ".join(where) if where else "") +
           " GROUP BY e.je_id ORDER BY e.entry_date DESC, e.je_id DESC LIMIT ?")
    return [dict(r) | {"amount": _cents(r["debit_cents"])} for r in conn.execute(sql, (*args, limit))]


def periods(conn: sqlite3.Connection) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM periods ORDER BY period")]


def payable(conn: sqlite3.Connection) -> list[dict]:
    """Posted invoices and credit notes this session could pay, with the reason one cannot be paid."""
    out = []
    for item in st.open_items(conn):
        hold = conn.execute("SELECT kind, control_id FROM holds WHERE doc_id = ? AND status = 'active' LIMIT 1",
                            (item.doc_id,)).fetchone()
        out.append({"doc_id": item.doc_id, "vendor": item.vendor_name, "vendor_id": item.vendor_id,
                    "doc_type": item.doc_type, "invoice_number": item.invoice_number, "due_date": item.due_date,
                    "amount": item.amount, "blocked": f"{hold['kind']} hold ({hold['control_id']})" if hold else None,
                    "session": item.doc_id.startswith("DOC-S-")})
    return out


def payments(conn: sqlite3.Connection, *, session_only: bool = True, limit: int = 200) -> list[dict]:
    sql = ("SELECT p.*, v.legal_name FROM payments p JOIN vendors v USING (vendor_id)"
           + (" WHERE p.payment_id LIKE 'PAY-S-%'" if session_only else "") + " ORDER BY p.created_at DESC LIMIT ?")
    return [dict(r) | {"amount": _cents(r["amount_cents"]),
                       "documents": [x[0] for x in conn.execute("SELECT doc_id FROM payment_allocations WHERE "
                                                                "payment_id = ?", (r["payment_id"],))]}
            for r in conn.execute(sql, (limit,))]


def vendors(conn: sqlite3.Connection) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM vendors ORDER BY legal_name")]


def vendor_detail(conn: sqlite3.Connection, vendor_id: str) -> dict:
    return {
        "vendor": dict(conn.execute("SELECT * FROM vendors WHERE vendor_id = ?", (vendor_id,)).fetchone() or {}),
        "invoices": [dict(r) | {"total": _cents(r["total_cents"])} for r in conn.execute(
            "SELECT doc_id, origin, invoice_number, invoice_date, due_date, status, total_cents FROM invoices "
            "WHERE vendor_id = ? ORDER BY invoice_date DESC, doc_id DESC", (vendor_id,))],
        "purchase_orders": [dict(r) | {"total": _cents(r["total_cents"])} for r in conn.execute(
            "SELECT * FROM purchase_orders WHERE vendor_id = ? ORDER BY order_date DESC", (vendor_id,))],
        "contracts": [dict(r) for r in conn.execute("SELECT * FROM contracts WHERE vendor_id = ?", (vendor_id,))],
        "changes": [dict(r) for r in conn.execute("SELECT * FROM vendor_changes WHERE vendor_id = ? ORDER BY "
                                                  "change_id DESC", (vendor_id,))],
    }


def payment_change_queue(conn: sqlite3.Connection) -> list[dict]:
    return [dict(r) | {"total": _cents(r["total_cents"])} for r in conn.execute(
        "SELECT h.hold_id, h.doc_id, h.reason, h.placed_at, i.invoice_number, i.total_cents, i.status, i.vendor_id, "
        "v.legal_name, v.bank_last4 FROM holds h JOIN invoices i USING (doc_id) LEFT JOIN vendors v USING (vendor_id) "
        "WHERE h.status = 'active' AND h.kind = 'payment' AND h.control_id = 'CTL-05' ORDER BY h.hold_id")]


def llm_usage(conn: sqlite3.Connection) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM llm_calls ORDER BY call_id DESC")]


def dashboard(conn: sqlite3.Connection, as_of: date) -> dict:
    docs = session_documents(conn)
    items = st.open_items(conn)
    soon = as_of + timedelta(days=7)
    due_soon = [i for i in items if i.due_date and i.due_date <= soon]
    return {
        "open_ap": sum((i.amount for i in items), Decimal("0")), "open_items": len(items),
        "due_7_days": sum((i.amount for i in due_soon), Decimal("0")), "due_7_count": len(due_soon),
        "documents": len(docs),
        "exceptions": sum(d["status"] == "exception" for d in docs),
        "pending_approval": sum(d["status"] == "pending_approval" for d in docs),
        "approved": sum(d["status"] == "approved" for d in docs),
        "posted": sum(d["status"] == "posted" for d in docs),
        "paid": sum(d["status"] in ("paid", "applied") for d in docs),
        "rejected": sum(d["status"] in ("rejected", "duplicate") for d in docs),
        "payment_holds": sum(d["payment_hold"] for d in docs),
        "posting_holds": sum(d["posting_hold"] for d in docs),
    }


def work_queue(conn: sqlite3.Connection, role: str, permissions: tuple[str, ...]) -> list[dict]:
    """What this persona can act on now, most urgent first."""
    from apfi.workflow.lifecycle import AUTHORITY

    items = []
    for d in session_documents(conn):
        if d["status"] == "exception" and "correct" in permissions:
            items.append({"doc_id": d["doc_id"], "action": "Resolve exception", "page": "exceptions",
                          "detail": ", ".join(d["failing"]) or "review"})
        elif d["status"] == "pending_approval" and d["approver"] and role in AUTHORITY.get(d["approver"], ()):
            items.append({"doc_id": d["doc_id"], "action": "Approve", "page": "approvals",
                          "detail": f"needs {ROLE_LABELS.get(d['approver'], d['approver'])}"})
        elif d["status"] == "approved" and "post" in permissions:
            items.append({"doc_id": d["doc_id"], "action": "Post to the ledger", "page": "approvals", "detail": ""})
        elif d["status"] == "posted" and d["payment_hold"] and "release_payment_hold" in permissions:
            items.append({"doc_id": d["doc_id"], "action": "Verify bank details", "page": "vendors",
                          "detail": "payment hold (CTL-05)"})
        elif d["status"] == "posted" and not d["payment_hold"] and "run_payments" in permissions:
            items.append({"doc_id": d["doc_id"], "action": "Include in a payment run", "page": "accounting",
                          "detail": ""})
    return items
