"""The application facade over the recorded extractions: isolation, replay, the demo flow and safe uploads.

These tests use the committed recordings in data/extraction_cache (replayed offline, ``cache_only``); no test
reaches the network. They are replay tests, not live AI evaluations.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from apfi.accounting.journal import Actor
from apfi.services import Environment, Session
from apfi.workflow.lifecycle import WorkflowError

CLERK = Actor("ap_clerk", "Jordan Ellis")
MANAGER = Actor("ap_manager", "Priya Natarajan")
HEAD = Actor("department_head", "Department Head")
CONTROLLER = Actor("controller", "Elena Brooks")
CFO = Actor("cfo", "Thomas Reyes")
TREASURY = Actor("treasury", "Grace Liu")


@pytest.fixture
def session(environment, tmp_path):
    s = Session.start(environment, base=tmp_path / "sessions")
    yield s
    s.end()


def _by_name(results):
    return {r.filename[:2]: r for r in results}


def test_every_sample_replays_from_its_recording_without_a_paid_call(session):
    results = session.process_samples(actor=CLERK)
    assert len(results) == 8
    assert {r.extraction for r in results} == {"extracted"}
    assert {r.source for r in results} == {"recorded"}
    assert all(r.booked_usd is None for r in results)


def test_the_samples_reach_their_designed_states(session):
    r = _by_name(session.process_samples(actor=CLERK))
    assert {k: r[k].status for k in r} == {
        "01": "pending_approval", "02": "pending_approval", "03": "exception", "04": "exception",
        "05": "exception", "06": "exception", "07": "exception", "08": "pending_approval"}
    failed = {k: {c.control_id for c in session.evaluation(r[k].doc_id).results
                  if c.outcome == "fail" and c.blocks_posting} for k in ("03", "04", "06", "07")}
    assert failed == {"03": {"CTL-06"}, "04": {"CTL-10"}, "06": {"CTL-07", "CTL-08"}, "07": {"CTL-02"}}
    ev8 = session.evaluation(r["08"].doc_id)
    assert [c.control_id for c in ev8.blocks_payment] == ["CTL-05"] and not ev8.blocks_posting


def test_the_demo_flow_over_recorded_extractions_reconciles(session):
    r = _by_name(session.process_samples(actor=CLERK))
    doc = {k: v.doc_id for k, v in r.items()}
    session.correct(doc["07"], field="po_number", value="PO-2026-0415", reason="PO omitted by the vendor",
                    evidence="the only open received PO for these items", actor=CLERK)
    session.reject(doc["03"], actor=MANAGER, reason="resubmission of a paid invoice", duplicate=True)
    for key, approver in (("01", MANAGER), ("02", HEAD), ("07", MANAGER), ("08", CFO)):
        session.approve(doc[key], actor=approver)
        session.post(doc[key], actor=CONTROLLER)
    with pytest.raises(Exception):
        session.pay([doc["08"]], actor=TREASURY)                 # payment hold: not paid before verification
    session.release_payment_hold(doc["08"], actor=TREASURY, verified=True, new_bank_last4="7731",
                                 reason="confirmed by phone at the number on file")
    payments = session.pay([doc["01"], doc["07"], doc["08"]], actor=TREASURY, payment_date=date(2026, 12, 15))
    assert payments
    session.reverse(doc["02"], actor=CONTROLLER, reason="demonstration reversal")
    for rec in session.reconciliations():
        assert rec.reconciled, (rec.name, rec.ledger, rec.subledger)
    assert session.trial_balance().balanced and session.balance_sheet().balanced


def test_a_clerk_cannot_approve_and_nothing_changes(session):
    r = _by_name(session.process_samples(["01_halvorsen_HAL-24871.pdf"], actor=CLERK))
    with pytest.raises(WorkflowError):
        session.approve(r["01"].doc_id, actor=CLERK)
    with session.reader() as conn:
        assert conn.execute("SELECT status FROM invoices WHERE doc_id = ?", (r["01"].doc_id,)).fetchone()[0] \
            == "pending_approval"


def test_two_sessions_never_see_each_other(environment, tmp_path):
    a = Session.start(environment, base=tmp_path)
    b = Session.start(environment, base=tmp_path)
    try:
        assert a.workspace.ledger != b.workspace.ledger
        a.process_samples(["01_halvorsen_HAL-24871.pdf"], actor=CLERK)
        with b.reader() as conn:
            assert conn.execute("SELECT COUNT(*) FROM invoices WHERE doc_id LIKE 'DOC-S-%'").fetchone()[0] == 0
        with a.reader() as conn:
            assert conn.execute("SELECT COUNT(*) FROM invoices WHERE doc_id LIKE 'DOC-S-%'").fetchone()[0] == 1
    finally:
        a.end()
        b.end()


def test_reset_restores_the_seeded_company_and_discards_uploads(session, root):
    before = session.trial_balance().total_debits
    data = (root / "data" / "samples" / "01_halvorsen_HAL-24871.pdf").read_bytes()
    [item] = session.process_files([("my invoice.pdf", data)], actor=CLERK)
    assert session.upload_path(item.doc_id) is not None
    session.reset()
    assert session.upload_path(item.doc_id) is None
    assert list(session.workspace.uploads.iterdir()) == []
    assert session.trial_balance().total_debits == before
    with session.reader() as conn:
        assert conn.execute("SELECT COUNT(*) FROM invoices WHERE doc_id LIKE 'DOC-S-%'").fetchone()[0] == 0


def test_an_upload_is_stored_under_its_document_id_never_its_filename(session, root):
    data = (root / "data" / "samples" / "01_halvorsen_HAL-24871.pdf").read_bytes()
    [item] = session.process_files([("../../escape.pdf", data)], actor=CLERK)
    path = session.upload_path(item.doc_id)
    assert path is not None and path.parent == session.workspace.uploads and path.name == f"{item.doc_id}.pdf"
    assert not (session.workspace.root.parent / "escape.pdf").exists()


def test_an_unrecorded_upload_without_live_ai_is_not_registered(session, root):
    data = (root / "data" / "samples" / "01_halvorsen_HAL-24871.pdf").read_bytes() + b"\n% changed\n"
    [item] = session.process_files([("changed.pdf", data)], actor=CLERK)
    assert item.extraction == "not_cached" and item.doc_id is None
    [item] = session.process_files([("changed.pdf", data)], actor=CLERK, mode="cache_first")
    assert item.extraction == "not_authorized" and item.doc_id is None


def test_a_rejected_file_is_registered_with_its_reason_and_never_kept(session, root):
    data = (root / "evaluation" / "fixtures" / "F05_macro_enabled.xlsx").read_bytes()
    [item] = session.process_files([("F05_macro_enabled.xlsx", data)], actor=CLERK)
    assert item.extraction == "intake_failed" and item.status == "extraction_failed"
    assert any("macro" in n.lower() for n in item.notes)
    assert session.upload_path(item.doc_id) is None


def test_coding_defers_to_the_arithmetic_root_cause(session, root):
    data = (root / "evaluation" / "fixtures" / "F07_multi_page_halvorsen.pdf").read_bytes()
    [item] = session.process_files([("F07_multi_page_halvorsen.pdf", data)], actor=CLERK)
    ev = session.evaluation(item.doc_id)
    assert ev.result("CTL-07").outcome == "fail"
    assert ev.result("CTL-16").outcome == "not_applicable" and "CTL-07" in ev.result("CTL-16").explanation


def test_resume_refuses_a_malformed_or_unknown_session_id(environment, tmp_path):
    assert Session.resume(environment, "../etc", base=tmp_path) is None
    assert Session.resume(environment, "0" * 32, base=tmp_path) is None
    s = Session.start(environment, base=tmp_path)
    try:
        again = Session.resume(environment, s.session_id, base=tmp_path)
        assert again is not None and again.workspace.ledger == s.workspace.ledger
    finally:
        s.end()


def test_reports_read_through_a_read_only_connection(session):
    with session.reader() as conn:
        with pytest.raises(Exception):
            conn.execute("UPDATE periods SET status = 'open'")
    open_ap = next(r for r in session.reconciliations() if r.name == "Accounts payable").subledger
    assert session.ap_aging().total == open_ap == Decimal("579730.42")


def test_the_template_cache_key_changes_with_the_schema(root, monkeypatch):
    from apfi.db import workspace

    before = workspace.template_fingerprint(root / "data" / "company")
    monkeypatch.setattr(workspace, "schema_sql", lambda: "-- a different schema")
    assert workspace.template_fingerprint(root / "data" / "company") != before


def test_resume_never_follows_a_path_out_of_the_session_folder(environment, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "ledger.db").write_bytes(b"not yours")
    (tmp_path / "sessions").mkdir()
    assert Session.resume(environment, "../outside", base=tmp_path / "sessions") is None


def test_approval_needs_the_permission_even_where_the_authority_table_allows_the_role(session, monkeypatch):
    from apfi.workflow import lifecycle

    r = _by_name(session.process_samples(["01_halvorsen_HAL-24871.pdf"], actor=CLERK))
    monkeypatch.setitem(lifecycle.AUTHORITY, "ap_manager", ("ap_manager", "treasury"))
    with pytest.raises(WorkflowError, match="cannot approve"):
        session.approve(r["01"].doc_id, actor=TREASURY)
