"""Build the template ledger from the company data files (``data/company``).

Two kinds of template exist. The **reference** template (the default, and the only one the application gives a
visitor) holds reference data only: the company, departments, chart of accounts, vendors, tax jurisdictions,
contracts, personas, the approval matrix, the period calendar, purchase orders and receiving records. It has no
invoices, journal entries, payments or balances, and its receiving records carry no accrual, so every account is
zero. The **history** template adds a year of synthetic transactions; it is a test fixture for the accounting
engine and the evaluation tools and never populates a visitor's session.

The history is loaded through the same rules as everything else: every journal entry is created as a draft
and posted by the database's own posting trigger (balanced, at least two lines, open period); invoices move
through their allowed statuses; payments pass the payment triggers. Periods are open while the history is
loaded, and January to October are closed at the end, with a recorded period event each.
"""

from __future__ import annotations

import csv
import hashlib
import json
import sqlite3
from pathlib import Path

from apfi.db.connection import connect, schema_sql, transaction
from apfi.money import to_cents, to_decimal
from apfi.text import core_number, normalize_document_number

SEED_FILES = ("company.json", "departments.csv", "chart_of_accounts.csv", "vendors.csv", "tax_jurisdictions.csv",
              "contracts.csv", "personas.csv", "approval_matrix.csv", "periods.csv", "purchase_orders.csv",
              "po_lines.csv", "goods_receipts.csv", "ap_invoices.csv", "ap_invoice_lines.csv", "payments.csv",
              "journal_entries.csv", "journal_lines.csv")
SYSTEM_ROLE, SYSTEM_NAME = "system", "History import"
REFERENCE_NAME = "Reference data"


class SeedError(RuntimeError):
    pass


def _rows(folder: Path, name: str) -> list[dict]:
    with (folder / name).open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def _cents(text: str) -> int | None:
    return to_cents(to_decimal(text)) if text not in ("", None) else None


def _bool(text: str) -> int:
    return 1 if text == "True" else 0


def data_fingerprint(folder: Path) -> str:
    digest = hashlib.sha256()
    for name in SEED_FILES:
        digest.update(name.encode())
        digest.update(hashlib.sha256((folder / name).read_bytes()).digest())
    return digest.hexdigest()


def build_template(data_dir: Path, out_path: Path, *, history: bool = False) -> str:
    """Create a fresh template ledger at ``out_path`` (which must not exist): reference data only, or with the
    synthetic history when ``history`` is set. Returns the data fingerprint."""
    data_dir, out_path = Path(data_dir), Path(out_path)
    if out_path.exists():
        raise SeedError(f"{out_path.name} already exists")
    missing = [n for n in SEED_FILES if not (data_dir / n).is_file()]
    if missing:
        raise SeedError(f"company data incomplete: {', '.join(missing)}")
    fingerprint = data_fingerprint(data_dir)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    conn = connect(out_path)
    try:
        conn.executescript(schema_sql())
        with transaction(conn):
            _load(conn, data_dir, fingerprint, history=history)
    except BaseException:
        conn.close()
        out_path.unlink(missing_ok=True)
        raise
    conn.close()
    return fingerprint


def _load(conn: sqlite3.Connection, folder: Path, fingerprint: str, *, history: bool) -> None:
    company = json.loads((folder / "company.json").read_text(encoding="utf-8"))
    ex = conn.execute
    for key, value in (("company", json.dumps(company, sort_keys=True)), ("data_fingerprint", fingerprint),
                       ("as_of", company["as_of"]), ("schema", "1"),
                       ("template", "history" if history else "reference")):
        ex("INSERT INTO meta (key, value) VALUES (?, ?)", (key, value))
    for r in _rows(folder, "departments.csv"):
        ex("INSERT INTO departments VALUES (?, ?, ?, ?)", (r["department"], r["name"], r["cost_center"], r["head"]))
    for r in _rows(folder, "chart_of_accounts.csv"):
        ex("INSERT INTO accounts VALUES (?, ?, ?, ?, ?, ?)",
           (r["account"], r["name"], r["type"], r["subtype"], r["normal_balance"], r["flags"]))
    for r in _rows(folder, "vendors.csv"):
        ex("INSERT INTO vendors VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
           (r["vendor_id"], r["legal_name"], r["aliases"], r["tax_id"], r["status"], r["category"],
            r["default_account"], r["default_department"], int(r["terms_days"]), r["terms_text"],
            _bool(r["po_required"]), r["remit_lines"], r["bank_last4"], r["email"], r["risk"], _bool(r["is_1099"]),
            _bool(r["taxable_goods"]), _bool(r["collects_tax"]), _bool(r["tax_exempt_purchase"]),
            r["invoice_prefix"]))
    for r in _rows(folder, "tax_jurisdictions.csv"):
        ex("INSERT INTO tax_jurisdictions VALUES (?, ?, ?, ?)", (r["code"], r["name"], r["rate"], r["note"]))
    for r in _rows(folder, "contracts.csv"):
        ex("INSERT INTO contracts VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
           (r["contract_id"], r["vendor_id"], r["kind"], r["description"], r["start_date"], r["end_date"],
            r["billing"], _cents(r["monthly_amount"]), _cents(r["not_to_exceed"]), r["department"], r["account"],
            r["status"]))
    for r in _rows(folder, "personas.csv"):
        ex("INSERT INTO personas VALUES (?, ?, ?, ?, ?)",
           (r["role"], r["name"], r["title"], _cents(r["approval_limit"]), r["permissions"]))
    for r in _rows(folder, "approval_matrix.csv"):
        ex("INSERT INTO approval_matrix (level, role, min_cents, max_cents, applies_to, note) VALUES (?,?,?,?,?,?)",
           (int(r["level"]), r["role"], _cents(r["min_amount"]), _cents(r["max_amount"]), r["applies_to"], r["note"]))
    periods = _rows(folder, "periods.csv")
    for r in periods:                                   # all open while the history is loaded
        ex("INSERT INTO periods VALUES (?, ?, ?, 'open')", (r["period"], r["start_date"], r["end_date"]))
    for r in _rows(folder, "purchase_orders.csv"):
        ex("INSERT INTO purchase_orders VALUES (?,?,?,?,?,?,?,?)",
           (r["po_number"], r["vendor_id"], r["department"], r["order_date"], r["freight_terms"], r["approved_by"],
            r["status"], _cents(r["total"])))
    for r in _rows(folder, "po_lines.csv"):
        ex("INSERT INTO po_lines VALUES (?,?,?,?,?,?,?,?,?)",
           (r["po_number"], int(r["line_no"]), r["item_code"], r["description"], r["quantity"], r["uom"],
            r["unit_price"], r["account"], _cents(r["amount"])))

    if history:
        _load_history(conn, folder)
    else:
        # Receiving records only: what purchasing received, with no accrual (je_id NULL), so no balance exists.
        for r in _rows(folder, "goods_receipts.csv"):
            ex("INSERT INTO goods_receipts VALUES (?,?,?,?,?,?,NULL)",
               (r["gr_number"], r["po_number"], int(r["line_no"]), r["receipt_date"], r["quantity"],
                _cents(r["amount"])))
    name, reason = (SYSTEM_NAME, "month-end close (history)") if history else \
        (REFERENCE_NAME, "closed before the demonstration period (period calendar)")
    for r in periods:
        if r["status"] == "closed":
            ex("UPDATE periods SET status = 'closed' WHERE period = ?", (r["period"],))
            ex("INSERT INTO period_events (period, action, actor_role, actor_name, reason, created_at) "
               "VALUES (?, 'close', ?, ?, ?, ?)", (r["period"], SYSTEM_ROLE, name, reason, r["end_date"]))
    ex("INSERT INTO audit_log (at, actor_role, actor_name, action, entity, entity_id, detail_json) "
       "VALUES (?, ?, ?, 'seed', 'ledger', 'template', ?)",
       (company["as_of"], SYSTEM_ROLE, name,
        json.dumps({"data_fingerprint": fingerprint, "template": "history" if history else "reference"})))


def _load_history(conn: sqlite3.Connection, folder: Path) -> None:
    """The synthetic transactions: invoices, payments, journal entries and receipts with their accruals."""
    ex = conn.execute
    invoices = _rows(folder, "ap_invoices.csv")
    for r in invoices:
        opening = r["opening"] == "True"
        number = r["invoice_number"]
        ex("INSERT INTO invoices (doc_id, origin, doc_type, filename, received_at, status, vendor_id, "
           "vendor_name_printed, invoice_number, normalized_number, core_number, invoice_date, due_date, "
           "subtotal_cents, tax_cents, total_cents, po_number, contract_id, extraction_source, confidence, "
           "posting_period, description) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
           (r["doc_id"], "history", "invoice", None, r["received_date"], "posted" if opening else "approved",
            r["vendor_id"], None, number, normalize_document_number(number), core_number(normalize_document_number(number)),
            r["invoice_date"], r["due_date"], _cents(r["subtotal"]), _cents(r["tax"]) or 0, _cents(r["total"]),
            r["po_number"] or None, r["contract_id"] or None, "history", None,
            None if opening else r["invoice_date"][:7], r["description"]))
    for r in _rows(folder, "ap_invoice_lines.csv"):
        ex("INSERT INTO invoice_lines VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
           (r["doc_id"], int(r["line_no"]), r["description"], r["item_code"] or None, r["quantity"] or None,
            r["unit_price"] or None, _cents(r["amount"]), None, r["account"], r["department"] or None,
            r["po_number"] or None, int(r["po_line"]) if r["po_line"] else None))

    lines_by_entry: dict[str, list[dict]] = {}
    for r in _rows(folder, "journal_lines.csv"):
        lines_by_entry.setdefault(r["je_id"], []).append(r)
    payments = {r["je_id"]: r for r in _rows(folder, "payments.csv")}
    for e in _rows(folder, "journal_entries.csv"):
        doc_id = e["reference"] if e["source"] == "ap_invoice" else None
        if e["source"] == "ap_payment":
            p = payments[e["je_id"]]
            ex("INSERT INTO payments VALUES (?,?,?,?,?,?,NULL,1,?,?,?)",
               (p["payment_id"], p["payment_date"], p["vendor_id"], _cents(p["amount"]), p["method"],
                p["bank_last4"], SYSTEM_ROLE, SYSTEM_NAME, p["payment_date"]))
            for d in p["doc_ids"].split(";"):
                total = ex("SELECT total_cents FROM invoices WHERE doc_id = ?", (d,)).fetchone()[0]
                ex("INSERT INTO payment_allocations VALUES (?, ?, ?)", (p["payment_id"], d, total))
        ex("INSERT INTO journal_entries (je_id, entry_date, period, source, reference, description, doc_id, "
           "status, created_at) VALUES (?,?,?,?,?,?,?, 'draft', ?)",
           (e["je_id"], e["entry_date"], e["period"], e["source"], e["reference"], e["description"], doc_id,
            e["entry_date"]))
        for x in lines_by_entry[e["je_id"]]:
            ex("INSERT INTO journal_lines VALUES (?,?,?,?,?,?,?)",
               (e["je_id"], int(x["line_no"]), x["account"], x["department"] or None, _cents(x["debit"]) or 0,
                _cents(x["credit"]) or 0, x["memo"]))
        ex("UPDATE journal_entries SET status = 'posted', posted_at = ?, posted_by_role = ?, posted_by_name = ? "
           "WHERE je_id = ?", (e["entry_date"], SYSTEM_ROLE, SYSTEM_NAME, e["je_id"]))
        if doc_id:
            ex("UPDATE invoices SET status = 'posted' WHERE doc_id = ?", (doc_id,))
        if e["source"] == "ap_payment":
            p = payments[e["je_id"]]
            ex("UPDATE payments SET je_id = ? WHERE payment_id = ? AND je_id IS NULL", (e["je_id"], p["payment_id"]))
            for d in p["doc_ids"].split(";"):
                ex("UPDATE invoices SET status = 'paid' WHERE doc_id = ?", (d,))
    for r in _rows(folder, "goods_receipts.csv"):
        ex("INSERT INTO goods_receipts VALUES (?,?,?,?,?,?,?)",
           (r["gr_number"], r["po_number"], int(r["line_no"]), r["receipt_date"], r["quantity"], _cents(r["amount"]),
            r["je_id"]))
