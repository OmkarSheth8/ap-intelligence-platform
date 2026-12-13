"""A visitor's session: it starts from reference data only (no invoices, entries, payments or balances) and its
books are built only from what the visitor processes, approves, posts and pays. The demo invoices are replayed
from their recorded extractions (no AI call); nothing here is live AI evaluation."""

from __future__ import annotations

import sqlite3
from decimal import Decimal
from pathlib import Path

import pytest

from apfi.accounting.journal import Actor
from apfi.assistant.index import load_index
from apfi.assistant.service import Assistant
from apfi.services import Session

CLERK = Actor("ap_clerk", "Jordan Ellis")
TRANSACTIONS = ("invoices", "invoice_lines", "journal_entries", "journal_lines", "payments", "payment_allocations",
                "approvals", "holds", "corrections")


@pytest.fixture
def session(reference_environment, tmp_path):
    s = Session.start(reference_environment, base=tmp_path / "sessions")
    yield s
    s.end()


def _count(s: Session, table: str) -> int:
    with s.reader() as conn:
        return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def test_a_new_session_has_reference_data_and_nothing_else(session):
    for table in TRANSACTIONS:
        assert _count(session, table) == 0, table
    for table in ("accounts", "vendors", "purchase_orders", "po_lines", "contracts", "personas", "periods"):
        assert _count(session, table) > 0, table
    with session.reader() as conn:
        assert conn.execute("SELECT value FROM meta WHERE key = 'template'").fetchone()[0] == "reference"
        # receiving records only: no receipt was accrued, so they carry no balance
        assert conn.execute("SELECT COUNT(*) FROM goods_receipts WHERE je_id IS NOT NULL").fetchone()[0] == 0
    tb = session.trial_balance()
    assert tb.total_debits == tb.total_credits == 0
    assert all(r.ledger == 0 and r.subledger == 0 for r in session.reconciliations())
    assert session.ap_aging().total == 0 and session.cash_flow().closing == 0
    bs, inc = session.balance_sheet(), session.income_statement()
    assert bs.assets.total == bs.liabilities.total == bs.total_equity == 0 and inc.net_income == 0


def test_the_application_never_asks_for_the_history_template():
    root = Path(__file__).resolve().parents[2]
    for path in (root / "app").rglob("*.py"):
        assert "history=True" not in path.read_text(encoding="utf-8"), path
    assert "history=True" not in (root / "streamlit_app.py").read_text(encoding="utf-8")


def test_the_demo_invoices_reach_their_states_in_an_empty_session(session):
    results = session.process_samples(actor=CLERK)
    by_name = {r.filename[:2]: r for r in results}
    assert [r.source for r in results] == ["recorded"] * 8
    with session.reader() as conn:
        failing = {d: sorted(r[0] for r in conn.execute(
            "SELECT control_id FROM control_results WHERE doc_id = ? AND outcome = 'fail' AND run_id = "
            "(SELECT MAX(run_id) FROM validation_runs WHERE doc_id = ?)", (d, d))) for d in
            (r.doc_id for r in results)}
    assert {k: r.status for k, r in by_name.items()} == {
        "01": "pending_approval", "02": "pending_approval", "03": "pending_approval", "04": "exception",
        "05": "exception", "06": "exception", "07": "exception", "08": "pending_approval"}
    assert failing[by_name["04"].doc_id] == ["CTL-10"]
    assert failing[by_name["05"].doc_id] == ["CTL-03", "CTL-04"]
    assert failing[by_name["06"].doc_id] == ["CTL-07", "CTL-08"]
    assert failing[by_name["07"].doc_id] == ["CTL-02"]
    # Without history, the resubmitted invoice (03) has nothing earlier to duplicate in this session.
    assert failing[by_name["03"].doc_id] == []
    assert failing[by_name["08"].doc_id] == ["CTL-05"]           # payment hold only


def test_processing_alone_changes_no_balance(session):
    session.process_samples(actor=CLERK)
    assert session.trial_balance().total_debits == 0
    assert session.ap_aging().total == 0 and session.cash_flow().net_change == 0


def test_an_unknown_vendor_is_reported_as_missing_reference_information(session):
    [r] = session.process_samples(["05_pellmont_PCS-1142.pdf"], actor=CLERK)
    with session.reader() as conn:
        text = conn.execute("SELECT explanation FROM control_results WHERE doc_id = ? AND control_id = 'CTL-04'",
                            (r.doc_id,)).fetchone()[0]
    assert "missing reference information, not a confirmed error" in text


def test_received_goods_without_an_accrual_go_to_inventory_and_the_books_reconcile(session):
    results = {r.filename[:2]: r.doc_id for r in session.process_samples(actor=CLERK)}
    po_doc, prepaid_doc = results["01"], results["08"]
    session.approve(po_doc, actor=Actor("ap_manager", "Priya Natarajan"))
    session.post(po_doc, actor=Actor("controller", "Elena Brooks"))
    with session.reader() as conn:
        lines = {r["account"]: (r["debit_cents"], r["credit_cents"]) for r in conn.execute(
            "SELECT l.account, l.debit_cents, l.credit_cents FROM journal_lines l JOIN journal_entries e "
            "USING (je_id) WHERE e.doc_id = ? AND e.status = 'posted'", (po_doc,))}
        coded = {r[0] for r in conn.execute("SELECT account FROM invoice_lines WHERE doc_id = ? AND po_number "
                                            "IS NOT NULL", (po_doc,))}
    assert lines == {"1200": (757000, 0), "5200": (8500, 0), "2000": (0, 765500)}
    assert coded == {"1200"} and "2050" not in lines
    session.pay([po_doc], actor=Actor("ap_manager", "Priya Natarajan"))
    session.approve(prepaid_doc, actor=Actor("cfo", "Thomas Reyes"))
    session.post(prepaid_doc, actor=Actor("controller", "Elena Brooks"))
    session.reverse(prepaid_doc, actor=Actor("controller", "Elena Brooks"), reason="entered in error")
    assert all(r.reconciled for r in session.reconciliations()) and session.trial_balance().balanced
    assert session.ap_aging().total == 0
    flow = session.cash_flow()
    assert flow.lines == [("Payments to vendors", Decimal("-7655.00"))] and flow.closing == Decimal("-7655.00")
    bs = session.balance_sheet()
    assert bs.assets.total == bs.liabilities.total + bs.total_equity


def test_reset_returns_to_an_empty_session(session):
    session.process_samples(["02_brightwater_vance_BV-2610.docx"], actor=CLERK)
    session.reset()
    for table in TRANSACTIONS:
        assert _count(session, table) == 0, table


def test_the_assistant_says_nothing_was_processed_and_never_reads_preloaded_records(reference_environment,
                                                                                     session):
    a = Assistant(reference_environment.loaded, load_index(reference_environment.loaded),
                  as_of=reference_environment.as_of)
    with session.reader() as conn:
        for question in ("How much do I owe vendors?", "Summarize my invoice records.", "Why was this invoice "
                         "flagged?", "What is our AP aging?", "Explain this journal entry."):
            answer = a.ask(question, conn)
            assert answer.text.startswith("No invoices have been processed in this session yet"), question
            assert not any(r.kind in ("invoice", "list", "summary", "journal") for r in answer.records)
        policy = a.ask("Who may approve a non-PO invoice of $12,000?", conn)
    assert "No invoices have been processed" not in policy.text and policy.sources


def test_the_assistant_counts_and_totals_this_sessions_invoices(reference_environment, session):
    session.process_samples(["01_halvorsen_HAL-24871.pdf", "05_pellmont_PCS-1142.pdf"], actor=CLERK)
    a = Assistant(reference_environment.loaded, load_index(reference_environment.loaded),
                  as_of=reference_environment.as_of)
    with session.reader() as conn:
        answer = a.ask("How many invoices have I processed?", conn)
        conn.execute("SELECT 1")
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("DELETE FROM meta")
    assert "processed 2 document(s)" in answer.text and "$9,505.00" in answer.text
    assert "1 flagged" in answer.text
