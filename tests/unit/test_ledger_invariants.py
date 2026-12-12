"""The seeded ledger reconciles, and the database itself refuses every change that would break an invariant.

These are financial-integrity tests: each trigger is exercised directly with SQL, so the protection holds even
if application code has a bug.
"""

from __future__ import annotations

import sqlite3
from decimal import Decimal

import pytest

from apfi.db.connection import connect_readonly, transaction

ABORT = (sqlite3.IntegrityError, sqlite3.OperationalError)


def one(conn, sql, *args):
    return conn.execute(sql, args).fetchone()[0]


def balance(conn, account: str) -> int:
    """Debit-positive balance of an account over posted entries, in cents."""
    return one(conn, "SELECT COALESCE(SUM(l.debit_cents - l.credit_cents), 0) FROM journal_lines l "
                     "JOIN journal_entries e USING (je_id) WHERE e.status = 'posted' AND l.account = ?", account)


# ----------------------------------------------------------------- reconciliations of the seed


def test_the_trial_balance_balances(conn):
    debits, credits = conn.execute("SELECT SUM(debit_cents), SUM(credit_cents) FROM journal_lines l JOIN "
                                   "journal_entries e USING (je_id) WHERE e.status = 'posted'").fetchone()
    assert debits == credits and debits > 0
    assert one(conn, "SELECT COUNT(*) FROM journal_entries WHERE status <> 'posted'") == 0


def test_every_entry_balances_on_its_own(conn):
    unbalanced = conn.execute("SELECT je_id FROM journal_lines GROUP BY je_id "
                              "HAVING SUM(debit_cents) <> SUM(credit_cents) OR COUNT(*) < 2").fetchall()
    assert unbalanced == []


def test_the_ap_control_account_equals_the_open_invoices(conn):
    open_items = one(conn, "SELECT COALESCE(SUM(total_cents), 0) FROM invoices WHERE status = 'posted'")
    assert -balance(conn, "2000") == open_items > 0


def test_grni_equals_goods_received_not_yet_invoiced(conn):
    received = one(conn, "SELECT SUM(amount_cents) FROM goods_receipts")
    invoiced_at_po_price = Decimal(0)
    for qty, price in conn.execute(
            "SELECT il.quantity, pl.unit_price FROM invoice_lines il JOIN invoices i USING (doc_id) "
            "JOIN po_lines pl ON pl.po_number = il.po_number AND pl.line_no = il.po_line "
            "WHERE i.status IN ('posted', 'paid') AND il.po_number IS NOT NULL"):
        invoiced_at_po_price += Decimal(qty) * Decimal(price) * 100
    assert -balance(conn, "2050") == received - int(invoiced_at_po_price)


def test_assets_equal_liabilities_plus_equity(conn):
    totals = dict(conn.execute(
        "SELECT a.type, SUM(l.debit_cents - l.credit_cents) FROM journal_lines l JOIN journal_entries e "
        "USING (je_id) JOIN accounts a USING (account) WHERE e.status = 'posted' GROUP BY a.type").fetchall())
    earnings = -(totals["revenue"] + totals["expense"])
    assert totals["asset"] == -totals["liability"] - totals["equity"] + earnings


def test_cash_never_went_negative(conn):
    running = 0
    for (amount,) in conn.execute(
            "SELECT l.debit_cents - l.credit_cents FROM journal_lines l JOIN journal_entries e USING (je_id) "
            "WHERE l.account = '1000' ORDER BY e.entry_date, e.je_id"):
        running += amount
        assert running >= 0


def test_periods_january_to_october_are_closed_with_a_recorded_event(conn):
    status = dict(conn.execute("SELECT period, status FROM periods").fetchall())
    assert all(status[f"2026-{m:02d}"] == "closed" for m in range(1, 11))
    assert status["2026-11"] == status["2026-12"] == "open"
    assert one(conn, "SELECT COUNT(*) FROM period_events WHERE action = 'close'") == 10


# ----------------------------------------------------------------- helpers for the trigger tests


def new_invoice(conn, doc_id="DOC-T-0001", vendor="VND-0103", total=10000, status="received"):
    conn.execute("INSERT INTO invoices (doc_id, origin, received_at, status, vendor_id, invoice_number, total_cents) "
                 "VALUES (?, 'upload', '2026-12-10', ?, ?, 'T-1', ?)", (doc_id, status, vendor, total))


def move(conn, doc_id, *statuses):
    for s in statuses:
        conn.execute("UPDATE invoices SET status = ? WHERE doc_id = ?", (s, doc_id))


def draft(conn, je_id, lines, *, date="2026-12-10", period="2026-12", source="adjustment", doc_id=None):
    conn.execute("INSERT INTO journal_entries (je_id, entry_date, period, source, description, doc_id, status, "
                 "created_at) VALUES (?, ?, ?, ?, 'test', ?, 'draft', 'now')", (je_id, date, period, source, doc_id))
    for n, (account, debit, credit) in enumerate(lines, start=1):
        conn.execute("INSERT INTO journal_lines VALUES (?, ?, ?, NULL, ?, ?, '')", (je_id, n, account, debit, credit))


def post(conn, je_id):
    conn.execute("UPDATE journal_entries SET status = 'posted', posted_at = 'now', posted_by_role = 'controller', "
                 "posted_by_name = 'Elena Brooks' WHERE je_id = ?", (je_id,))


def approve_invoice(conn, doc_id, total=10000):
    move(conn, doc_id, "extracted", "validated", "pending_approval")
    conn.execute("INSERT INTO approvals (doc_id, role, name, decision, amount_cents, created_at) "
                 "VALUES (?, 'ap_manager', 'Priya Natarajan', 'approved', ?, 'now')", (doc_id, total))
    move(conn, doc_id, "approved")


def posted_invoice(conn, doc_id="DOC-T-0001", total=10000):
    new_invoice(conn, doc_id, total=total)
    approve_invoice(conn, doc_id, total)
    draft(conn, f"JE-{doc_id}", [("6600", total, 0), ("2000", 0, total)], source="ap_invoice", doc_id=doc_id)
    post(conn, f"JE-{doc_id}")
    move(conn, doc_id, "posted")


# ----------------------------------------------------------------- journal entries


def test_a_balanced_entry_posts(conn):
    draft(conn, "JE-T-1", [("6600", 500, 0), ("1000", 0, 500)])
    post(conn, "JE-T-1")
    assert one(conn, "SELECT status FROM journal_entries WHERE je_id = 'JE-T-1'") == "posted"


@pytest.mark.parametrize("lines, message", [
    ([("6600", 500, 0), ("1000", 0, 499)], "debits must equal credits"),
    ([("6600", 500, 0)], "at least two lines"),
])
def test_an_unbalanced_or_one_line_entry_never_posts(conn, lines, message):
    draft(conn, "JE-T-1", lines)
    with pytest.raises(ABORT, match=message):
        post(conn, "JE-T-1")


def test_nothing_posts_to_a_closed_period_or_outside_its_period(conn):
    draft(conn, "JE-T-1", [("6600", 500, 0), ("1000", 0, 500)], date="2026-10-15", period="2026-10")
    with pytest.raises(ABORT, match="period is closed"):
        post(conn, "JE-T-1")
    draft(conn, "JE-T-2", [("6600", 500, 0), ("1000", 0, 500)], date="2026-11-30", period="2026-12")
    with pytest.raises(ABORT, match="outside its period"):
        post(conn, "JE-T-2")


def test_an_entry_is_created_as_a_draft_and_posting_records_who(conn):
    with pytest.raises(ABORT, match="created as a draft"):
        conn.execute("INSERT INTO journal_entries (je_id, entry_date, period, source, description, status, "
                     "created_at) VALUES ('JE-T-1', '2026-12-01', '2026-12', 'adjustment', 'x', 'posted', 'now')")
    draft(conn, "JE-T-2", [("6600", 500, 0), ("1000", 0, 500)])
    with pytest.raises(ABORT, match="who posted"):
        conn.execute("UPDATE journal_entries SET status = 'posted' WHERE je_id = 'JE-T-2'")


def test_posted_entries_and_lines_are_immutable(conn):
    je = one(conn, "SELECT je_id FROM journal_entries WHERE status = 'posted' LIMIT 1")
    with pytest.raises(ABORT):
        conn.execute("UPDATE journal_entries SET description = 'changed' WHERE je_id = ?", (je,))
    with pytest.raises(ABORT):
        conn.execute("DELETE FROM journal_entries WHERE je_id = ?", (je,))
    with pytest.raises(ABORT):
        conn.execute("UPDATE journal_lines SET debit_cents = debit_cents + 1 WHERE je_id = ?", (je,))
    with pytest.raises(ABORT, match="never changed"):              # a change no CHECK constraint would stop
        conn.execute("UPDATE journal_lines SET memo = 'edited' WHERE je_id = ?", (je,))
    with pytest.raises(ABORT):
        conn.execute("DELETE FROM journal_lines WHERE je_id = ?", (je,))
    with pytest.raises(ABORT, match="only to a draft"):
        conn.execute("INSERT INTO journal_lines VALUES (?, 99, '6600', NULL, 1, 0, '')", (je,))


def test_a_line_is_either_a_debit_or_a_credit(conn):
    conn.execute("INSERT INTO journal_entries (je_id, entry_date, period, source, description, status, created_at) "
                 "VALUES ('JE-T-1', '2026-12-01', '2026-12', 'adjustment', 'x', 'draft', 'now')")
    for debit, credit in ((5, 5), (0, 0), (-5, 0)):
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO journal_lines VALUES ('JE-T-1', 1, '6600', NULL, ?, ?, '')", (debit, credit))


# ----------------------------------------------------------------- invoices, approval, posting


def test_a_new_document_starts_as_received_and_follows_the_allowed_transitions(conn):
    with pytest.raises(ABORT, match="starts as received"):
        new_invoice(conn, status="approved")
    new_invoice(conn)
    for skipped in ("pending_approval", "approved", "paid", "validated"):
        with pytest.raises(ABORT):
            move(conn, "DOC-T-0001", skipped)
    with pytest.raises(ABORT, match="not allowed"):
        move(conn, "DOC-T-0001", "pending_approval")
    with pytest.raises(ABORT):
        conn.execute("DELETE FROM invoices WHERE doc_id = 'DOC-T-0001'")


def test_approval_needs_a_recorded_approval_and_no_posting_hold(conn):
    new_invoice(conn)
    move(conn, "DOC-T-0001", "extracted", "validated", "pending_approval")
    with pytest.raises(ABORT, match="recorded approval"):
        move(conn, "DOC-T-0001", "approved")
    conn.execute("INSERT INTO holds (doc_id, kind, control_id, reason, status, placed_at) "
                 "VALUES ('DOC-T-0001', 'posting', 'CTL-06', 'duplicate', 'active', 'now')")
    conn.execute("INSERT INTO approvals (doc_id, role, name, decision, amount_cents, created_at) "
                 "VALUES ('DOC-T-0001', 'ap_manager', 'Priya Natarajan', 'approved', 10000, 'now')")
    with pytest.raises(ABORT, match="posting hold"):
        move(conn, "DOC-T-0001", "approved")


def test_only_an_approved_invoice_without_a_posting_hold_is_posted(conn):
    new_invoice(conn)
    move(conn, "DOC-T-0001", "extracted", "validated", "pending_approval")
    draft(conn, "JE-A", [("6600", 10000, 0), ("2000", 0, 10000)], source="ap_invoice", doc_id="DOC-T-0001")
    with pytest.raises(ABORT, match="approved invoice"):
        post(conn, "JE-A")


def test_an_approved_invoice_with_a_new_posting_hold_is_not_posted(conn):
    new_invoice(conn)
    approve_invoice(conn, "DOC-T-0001")
    conn.execute("INSERT INTO holds (doc_id, kind, control_id, reason, status, placed_at) "
                 "VALUES ('DOC-T-0001', 'posting', 'CTL-15', 'period closed', 'active', 'now')")
    draft(conn, "JE-A", [("6600", 10000, 0), ("2000", 0, 10000)], source="ap_invoice", doc_id="DOC-T-0001")
    with pytest.raises(ABORT, match="without a posting hold"):
        post(conn, "JE-A")


def test_an_invoice_cannot_be_marked_posted_without_its_entry(conn):
    new_invoice(conn)
    approve_invoice(conn, "DOC-T-0001")
    with pytest.raises(ABORT, match="posted journal entry"):
        move(conn, "DOC-T-0001", "posted")


def test_an_invoice_is_posted_at_most_once(conn):
    posted_invoice(conn)
    with pytest.raises(sqlite3.IntegrityError):
        draft(conn, "JE-AGAIN", [("6600", 10000, 0), ("2000", 0, 10000)], source="ap_invoice", doc_id="DOC-T-0001")


def test_a_posted_invoice_is_frozen(conn):
    posted_invoice(conn)
    with pytest.raises(ABORT, match="reverse it instead"):
        conn.execute("UPDATE invoices SET total_cents = 1 WHERE doc_id = 'DOC-T-0001'")


def test_segregation_of_duties_and_approval_limits(conn):
    new_invoice(conn, total=6_000_000)
    conn.execute("INSERT INTO corrections (doc_id, field, old_value, new_value, reason, evidence, actor_role, "
                 "actor_name, created_at) VALUES ('DOC-T-0001', 'po_number', NULL, 'PO-1', 'r', 'e', "
                 "'controller', 'Elena Brooks', 'now')")
    with pytest.raises(ABORT, match="segregation of duties"):
        conn.execute("INSERT INTO approvals (doc_id, role, name, decision, amount_cents, created_at) "
                     "VALUES ('DOC-T-0001', 'controller', 'Elena Brooks', 'approved', 100000, 'now')")
    with pytest.raises(ABORT, match="limit"):
        conn.execute("INSERT INTO approvals (doc_id, role, name, decision, amount_cents, created_at) "
                     "VALUES ('DOC-T-0001', 'controller', 'Elena Brooks', 'approved', 6000000, 'now')")
    conn.execute("INSERT INTO approvals (doc_id, role, name, decision, amount_cents, created_at) "
                 "VALUES ('DOC-T-0001', 'cfo', 'Thomas Reyes', 'approved', 6000000, 'now')")


# ----------------------------------------------------------------- holds and payments


def test_holds_are_only_released_with_who_and_why_and_bank_holds_only_by_treasury(conn):
    new_invoice(conn)
    conn.execute("INSERT INTO holds (doc_id, kind, control_id, reason, status, placed_at) "
                 "VALUES ('DOC-T-0001', 'payment', 'CTL-05', 'bank change', 'active', 'now')")
    with pytest.raises(ABORT, match="with who and why"):
        conn.execute("UPDATE holds SET status = 'released' WHERE doc_id = 'DOC-T-0001'")
    with pytest.raises(ABORT, match="only treasury"):
        conn.execute("UPDATE holds SET status = 'released', released_at = 'now', released_by_role = 'ap_manager', "
                     "released_by_name = 'Priya Natarajan', release_reason = 'ok' WHERE doc_id = 'DOC-T-0001'")
    with pytest.raises(ABORT):
        conn.execute("DELETE FROM holds WHERE doc_id = 'DOC-T-0001'")
    conn.execute("UPDATE holds SET status = 'released', released_at = 'now', released_by_role = 'treasury', "
                 "released_by_name = 'Grace Liu', release_reason = 'verified by phone' WHERE doc_id = 'DOC-T-0001'")


def pay(conn, doc_id, amount, bank="1187", payment_id="PAY-T-1"):
    conn.execute("INSERT INTO payments (payment_id, payment_date, vendor_id, amount_cents, method, bank_last4, "
                 "created_by_role, created_by_name, created_at) VALUES (?, '2026-12-15', 'VND-0103', ?, 'ACH', ?, "
                 "'treasury', 'Grace Liu', 'now')", (payment_id, amount, bank))
    conn.execute("INSERT INTO payment_allocations VALUES (?, ?, ?)", (payment_id, doc_id, amount))


def test_payments_go_only_to_the_bank_account_on_file(conn):
    posted_invoice(conn)
    with pytest.raises(ABORT, match="bank account on file"):
        pay(conn, "DOC-T-0001", 10000, bank="7731")


def test_only_a_posted_invoice_without_any_hold_is_paid_in_full(conn):
    new_invoice(conn)
    with pytest.raises(ABORT, match="only a posted invoice"):
        pay(conn, "DOC-T-0001", 10000)
    posted_invoice(conn, "DOC-T-0002")
    with pytest.raises(ABORT, match="paid in full"):
        pay(conn, "DOC-T-0002", 9000, payment_id="PAY-T-2")
    conn.execute("INSERT INTO holds (doc_id, kind, control_id, reason, status, placed_at) "
                 "VALUES ('DOC-T-0002', 'payment', 'CTL-05', 'bank change', 'active', 'now')")
    with pytest.raises(ABORT, match="on hold"):
        pay(conn, "DOC-T-0002", 10000, payment_id="PAY-T-3")


def test_a_paid_status_needs_a_payment(conn):
    posted_invoice(conn)
    with pytest.raises(ABORT, match="only through a payment"):
        move(conn, "DOC-T-0001", "paid")


# ----------------------------------------------------------------- master data, audit, read-only access


def test_a_bank_account_change_needs_a_recorded_change_first(conn):
    with pytest.raises(ABORT, match="recorded change"):
        conn.execute("UPDATE vendors SET bank_last4 = '7731' WHERE vendor_id = 'VND-0105'")
    conn.execute("INSERT INTO vendor_changes (vendor_id, field, old_value, new_value, reason, actor_role, actor_name, "
                 "created_at) VALUES ('VND-0105', 'bank_last4', '2290', '7731', 'verified by phone', 'treasury', "
                 "'Grace Liu', 'now')")
    conn.execute("UPDATE vendors SET bank_last4 = '7731' WHERE vendor_id = 'VND-0105'")


APPEND_ONLY_ROWS = {
    "approvals": "INSERT INTO approvals (doc_id, role, name, decision, amount_cents, created_at) "
                 "VALUES ('DOC-T-0001', 'cfo', 'Thomas Reyes', 'rejected', 1, 'now')",
    "corrections": "INSERT INTO corrections (doc_id, field, reason, evidence, actor_role, actor_name, created_at) "
                   "VALUES ('DOC-T-0001', 'po_number', 'r', 'e', 'ap_clerk', 'Jordan Ellis', 'now')",
    "control_results": "INSERT INTO control_results VALUES (1, 'DOC-T-0001', 'CTL-01', 'n', 'pass', 'info', '{}', "
                       "'e', 'r', 0, 0, NULL, NULL)",
    "extractions": "INSERT INTO extractions (doc_id, source, record_json, verification_json, created_at) "
                   "VALUES ('DOC-T-0001', 'recorded', '{}', '{}', 'now')",
    "vendor_changes": "INSERT INTO vendor_changes (vendor_id, field, reason, actor_role, actor_name, created_at) "
                      "VALUES ('VND-0101', 'email', 'r', 'ap_manager', 'Priya Natarajan', 'now')",
    "llm_calls": "INSERT INTO llm_calls (at, purpose, model, status, attempts) VALUES ('now', 't', 'm', 'ok', 1)",
}


@pytest.mark.parametrize("table", ["audit_log", "approvals", "corrections", "control_results", "extractions",
                                   "vendor_changes", "period_events", "llm_calls"])
def test_records_are_append_only(conn, table):
    new_invoice(conn)
    conn.execute("INSERT INTO validation_runs (doc_id, trigger, created_at) VALUES ('DOC-T-0001', 't', 'now')")
    if table in APPEND_ONLY_ROWS:
        conn.execute(APPEND_ONLY_ROWS[table])
    assert one(conn, f"SELECT COUNT(*) FROM {table}") > 0
    with pytest.raises(ABORT, match="append-only"):
        conn.execute(f"DELETE FROM {table}")
    with pytest.raises(ABORT, match="append-only"):
        conn.execute(f"UPDATE {table} SET rowid = rowid")


@pytest.mark.parametrize("table", ["vendors", "accounts", "departments", "periods", "purchase_orders",
                                   "goods_receipts", "invoice_lines", "payments", "payment_allocations"])
def test_master_and_transaction_data_are_never_deleted(conn, table):
    with pytest.raises(ABORT):
        conn.execute(f"DELETE FROM {table}")


def test_a_read_only_connection_cannot_write(ledger_path):
    ro = connect_readonly(ledger_path)
    try:
        with pytest.raises(sqlite3.OperationalError):
            ro.execute("INSERT INTO audit_log (at, actor_role, actor_name, action, entity, entity_id) "
                       "VALUES ('now', 'x', 'x', 'x', 'x', 'x')")
        assert ro.execute("SELECT COUNT(*) FROM vendors").fetchone()[0] == 20
    finally:
        ro.close()


def test_a_failed_transaction_leaves_nothing_behind(conn):
    before = one(conn, "SELECT COUNT(*) FROM journal_entries")
    with pytest.raises(ABORT):
        with transaction(conn):
            draft(conn, "JE-T-1", [("6600", 500, 0), ("1000", 0, 400)])
            post(conn, "JE-T-1")
    assert one(conn, "SELECT COUNT(*) FROM journal_entries") == before


def test_personas_and_the_approval_matrix_never_change(conn):
    with pytest.raises(ABORT, match="never change"):
        conn.execute("UPDATE personas SET permissions = permissions || ';approve' WHERE role = 'ap_clerk'")
    with pytest.raises(ABORT, match="never change"):
        conn.execute("UPDATE personas SET approval_limit_cents = NULL")
    with pytest.raises(ABORT, match="never change"):
        conn.execute("UPDATE approval_matrix SET level = level + 1")
    with pytest.raises(ABORT):
        conn.execute("DELETE FROM personas WHERE role = 'cfo'")
    with pytest.raises(ABORT):
        conn.execute("DELETE FROM approval_matrix")
