"""The invoice lifecycle end to end on a private copy of the seeded ledger, with mocked extractions verified by
the real deterministic code. These are workflow tests, not AI evaluation results."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from apfi.accounting.journal import Actor
from apfi.extract.engine import load_setup
from apfi.policy import load_policy
from apfi.reference.lookups import Reference
from apfi.workflow import lifecycle as wf
from helpers.samples import mocked_outcome

CLERK = Actor("ap_clerk", "Jordan Ellis")
MANAGER = Actor("ap_manager", "Priya Natarajan")
HEAD = Actor("department_head", "Department Head (acting for the invoice's department)")
CONTROLLER = Actor("controller", "Elena Brooks")
CFO = Actor("cfo", "Thomas Reyes")
TREASURY = Actor("treasury", "Grace Liu")
AS_OF = date(2026, 12, 15)


@pytest.fixture(scope="module")
def setup(settings):
    return load_setup(settings)


@pytest.fixture(scope="module")
def policy(root):
    return load_policy(root).policy


@pytest.fixture
def env(conn, setup, policy, root):
    ref = Reference(conn)

    def process(name: str):
        out = mocked_outcome(setup, root / "data" / "samples" / name)
        doc = wf.register_document(conn, origin="sample", filename=name, sha256=out.intake.sha256,
                                   file_format=out.intake.source_format, actor=CLERK)
        wf.record_extraction(conn, doc, out, actor=CLERK)
        return doc, wf.validate(conn, ref, policy, doc, trigger="processing")

    return conn, ref, policy, process


def one(conn, sql, *args):
    return conn.execute(sql, args).fetchone()[0]


def balance(conn, account):
    return one(conn, "SELECT COALESCE(SUM(debit_cents - credit_cents), 0) FROM journal_lines JOIN journal_entries "
                     "USING (je_id) WHERE status = 'posted' AND account = ?", account)


def assert_reconciles(conn):
    debits, credits = conn.execute("SELECT SUM(debit_cents), SUM(credit_cents) FROM journal_lines JOIN "
                                   "journal_entries USING (je_id) WHERE status = 'posted'").fetchone()
    assert debits == credits
    open_ap = one(conn, "SELECT COALESCE(SUM(total_cents), 0) FROM invoices WHERE status = 'posted'")
    assert -balance(conn, "2000") == open_ap


def je_lines(conn, je_id):
    return sorted((r["account"], r["department"], r["debit_cents"], r["credit_cents"])
                  for r in conn.execute("SELECT * FROM journal_lines WHERE je_id = ?", (je_id,)))


def test_a_po_invoice_matches_three_ways_is_approved_posted_and_paid(env):
    conn, ref, policy, process = env
    doc, ev = process("01_halvorsen_HAL-24871.pdf")
    assert ev.status == "pending_approval" and wf.recommended_action(ev.results) == "approve_and_post"
    assert {r.control_id: r.outcome for r in ev.results}["CTL-11"] == "pass"
    assert ev.required_role == "ap_manager"
    assert je_lines(conn, ev.draft_je) == [("2000", None, 0, 765500), ("2050", None, 757000, 0),
                                           ("5200", "OPS", 8500, 0)]
    grni_before = balance(conn, "2050")
    with pytest.raises(wf.WorkflowError, match="ap manager"):
        wf.approve(conn, ref, policy, doc, actor=HEAD)
    wf.approve(conn, ref, policy, doc, actor=MANAGER)
    je = wf.post(conn, ref, policy, doc, actor=MANAGER)
    assert one(conn, "SELECT status FROM journal_entries WHERE je_id = ?", je) == "posted"
    assert balance(conn, "2050") - grni_before == 757000
    assert_reconciles(conn)
    [payment] = wf.pay(conn, policy, [doc], actor=TREASURY, payment_date=AS_OF)
    assert one(conn, "SELECT status FROM invoices WHERE doc_id = ?", doc) == "paid"
    assert one(conn, "SELECT bank_last4 FROM payments WHERE payment_id = ?", payment) == "4416"
    assert_reconciles(conn)
    with pytest.raises(wf.WorkflowError):
        wf.post(conn, ref, policy, doc, actor=MANAGER)           # posted once, ever


def test_a_missing_po_is_added_by_a_clerk_and_the_clerk_cannot_approve_it(env):
    conn, ref, policy, process = env
    doc, ev = process("07_halvorsen_HAL-24903.xlsx")
    ctl02 = ev.result("CTL-02")
    assert ev.status == "exception" and ctl02.outcome == "fail" and "PO-2026-0415" in ctl02.resolution
    assert one(conn, "SELECT COUNT(*) FROM holds WHERE doc_id = ? AND status = 'active'", doc) >= 1
    with pytest.raises(wf.WorkflowError, match="not issued"):
        wf.apply_correction(conn, ref, policy, doc, field="po_number", value="PO-2026-0398", reason="r",
                            evidence="e", actor=CLERK)
    with pytest.raises(wf.WorkflowError, match="amounts are never changed"):
        wf.apply_correction(conn, ref, policy, doc, field="total", value="1.00", reason="r", evidence="e",
                            actor=CLERK)
    ev = wf.apply_correction(conn, ref, policy, doc, field="po_number", value="PO-2026-0415",
                             reason="PO number omitted by the vendor", evidence="Only open received PO with MB-44 "
                             "x 300 at $6.75", actor=CLERK)
    assert ev.status == "pending_approval" and ev.required_role == "ap_manager"
    assert one(conn, "SELECT COUNT(*) FROM holds WHERE doc_id = ? AND status = 'active'", doc) == 0
    assert je_lines(conn, ev.draft_je) == [("2000", None, 0, 202500), ("2050", None, 202500, 0)]
    # Segregation of duties: a corrector never approves; here a manager who corrects is also refused.
    wf.apply_correction(conn, ref, policy, doc, field="department", value="OPS", reason="confirm",
                        evidence="receiving dock B", actor=Actor("ap_clerk", "Priya Natarajan"))
    with pytest.raises(wf.WorkflowError, match="segregation of duties"):
        wf.approve(conn, ref, policy, doc, actor=MANAGER)
    wf.approve(conn, ref, policy, doc, actor=CONTROLLER)
    wf.post(conn, ref, policy, doc, actor=CONTROLLER)
    assert_reconciles(conn)


def test_goods_that_require_a_po_are_never_coded_before_the_po_is_known(env):
    # Coding guide 1.1: received inventory clears GRNI, which the receipt credited. Coding it to the vendor's
    # default inventory account before the PO is known would count the goods twice if it were ever posted.
    conn, ref, policy, process = env
    doc, ev = process("07_halvorsen_HAL-24903.xlsx")
    ctl16 = ev.result("CTL-16")
    assert ctl16.outcome == "not_applicable" and "CTL-02" in ctl16.explanation
    assert ev.coding.waits_for_po and not ev.coding.lines
    coded = {r[0] for r in conn.execute("SELECT account FROM invoice_lines WHERE doc_id = ?", (doc,))}
    assert coded == {None}
    ev = wf.apply_correction(conn, ref, policy, doc, field="po_number", value="PO-2026-0415", reason="omitted",
                             evidence="only open received PO with the billed item", actor=CLERK)
    assert ev.result("CTL-16").outcome == "pass"
    assert {r[0] for r in conn.execute("SELECT account FROM invoice_lines WHERE doc_id = ?", (doc,))} == {"2050"}


def test_a_bank_change_is_posted_but_not_paid_until_treasury_verifies(env):
    conn, ref, policy, process = env
    doc, ev = process("08_lumenstack_LSA-2027-001.pdf")
    assert ev.status == "pending_approval" and ev.required_role == "cfo"
    assert wf.recommended_action(ev.results) == "approve_and_post_payment_hold"
    assert je_lines(conn, ev.draft_je) == [("1310", None, 3600000, 0), ("2000", None, 0, 3600000)]
    for actor in (MANAGER, CONTROLLER):
        with pytest.raises(wf.WorkflowError):
            wf.approve(conn, ref, policy, doc, actor=actor)
    wf.approve(conn, ref, policy, doc, actor=CFO)
    wf.post(conn, ref, policy, doc, actor=MANAGER)
    with pytest.raises(wf.WorkflowError, match="active hold"):
        wf.pay(conn, policy, [doc], actor=TREASURY, payment_date=AS_OF)
    with pytest.raises(wf.WorkflowError, match="cannot release payment hold"):
        wf.release_payment_hold(conn, doc, actor=MANAGER, verified=True, reason="ok", new_bank_last4="7731")
    wf.release_payment_hold(conn, doc, actor=TREASURY, verified=True, new_bank_last4="7731",
                            reason="confirmed by phone with the vendor's controller at the number on file")
    assert one(conn, "SELECT bank_last4 FROM vendors WHERE vendor_id = 'VND-0105'") == "7731"
    [payment] = wf.pay(conn, policy, [doc], actor=TREASURY, payment_date=AS_OF)
    assert one(conn, "SELECT amount_cents FROM payments WHERE payment_id = ?", payment) == 3600000
    assert_reconciles(conn)


def test_a_non_po_engagement_invoice_goes_to_the_department_head(env):
    conn, ref, policy, process = env
    doc, ev = process("02_brightwater_vance_BV-2610.docx")
    assert ev.status == "pending_approval" and ev.required_role == "department_head"
    assert je_lines(conn, ev.draft_je) == [("2000", None, 0, 500000), ("6300", "LEG", 500000, 0)]
    wf.approve(conn, ref, policy, doc, actor=HEAD)
    wf.post(conn, ref, policy, doc, actor=CONTROLLER)
    reversal = wf.reverse(conn, ref, doc, actor=CONTROLLER, reason="billed in error")
    assert one(conn, "SELECT status FROM invoices WHERE doc_id = ?", doc) == "reversed"
    assert one(conn, "SELECT reverses_je_id FROM journal_entries WHERE je_id = ?", reversal) is not None
    assert_reconciles(conn)


def test_the_same_file_twice_is_a_duplicate_and_is_never_posted(env):
    conn, ref, policy, process = env
    first, _ = process("02_brightwater_vance_BV-2610.docx")
    second, ev = process("02_brightwater_vance_BV-2610.docx")
    assert ev.status == "exception" and ev.result("CTL-06").outcome == "fail"
    assert wf.recommended_action(ev.results) == "reject_duplicate"
    with pytest.raises(wf.WorkflowError):
        wf.approve(conn, ref, policy, second, actor=HEAD)
    wf.reject(conn, second, actor=MANAGER, reason="duplicate of " + first, duplicate=True)
    assert one(conn, "SELECT status FROM invoices WHERE doc_id = ?", second) == "duplicate"


def test_a_closed_period_moves_posting_to_the_earliest_open_period(env):
    conn, ref, policy, process = env
    doc, ev = process("02_brightwater_vance_BV-2610.docx")            # dated 2026-11-30
    wf.approve(conn, ref, policy, doc, actor=HEAD)
    with pytest.raises(wf.WorkflowError):
        wf.set_period(conn, "2026-11", status="closed", actor=MANAGER, reason="close")
    wf.set_period(conn, "2026-11", status="closed", actor=CONTROLLER, reason="November close")
    je = wf.post(conn, ref, policy, doc, actor=CONTROLLER)
    assert conn.execute("SELECT entry_date, period FROM journal_entries WHERE je_id = ?", (je,)).fetchone()[:] \
        == ("2026-12-01", "2026-12")
    assert_reconciles(conn)


def test_every_action_is_audited(env):
    conn, ref, policy, process = env
    doc, _ = process("01_halvorsen_HAL-24871.pdf")
    wf.approve(conn, ref, policy, doc, actor=MANAGER)
    actions = [r[0] for r in conn.execute("SELECT action FROM audit_log WHERE entity_id = ? ORDER BY event_id", (doc,))]
    assert actions == ["receive", "extract", "validate", "approve"]


@pytest.mark.parametrize("name, failed, action", [
    ("03_northgate_10458.pdf", {"CTL-06"}, "reject_duplicate"),
    ("04_keswick_KES-88317.xlsx", {"CTL-10"}, "hold_match_exception"),
    ("05_pellmont_PCS-1142.pdf", {"CTL-04"}, "hold_vendor"),
    ("06_ostrava_OLS-30552.docx", {"CTL-07", "CTL-08"}, "reject_request_correction"),
])
def test_exceptions_are_held_with_their_root_cause_only(env, name, failed, action):
    conn, ref, policy, process = env
    doc, ev = process(name)
    assert ev.status == "exception"
    assert {r.control_id for r in ev.results if r.outcome == "fail"} == failed
    assert wf.recommended_action(ev.results) == action
    assert ev.draft_je is None
    held = {r[0] for r in conn.execute("SELECT control_id FROM holds WHERE doc_id = ? AND status = 'active' "
                                       "AND kind = 'posting'", (doc,))}
    assert held == failed


def test_an_unknown_vendor_gets_a_suggestion_but_no_coding_or_payment(env):
    conn, ref, policy, process = env
    doc, ev = process("05_pellmont_PCS-1142.pdf")
    assert ev.coding.suggestions[0]["account"] == "6950" and ev.coding.needs_confirmation
    kinds = {r[0] for r in conn.execute("SELECT kind FROM holds WHERE doc_id = ? AND status = 'active'", (doc,))}
    assert kinds == {"posting", "payment"}
    with pytest.raises(wf.WorkflowError, match="onboarding"):
        wf.apply_correction(conn, ref, policy, doc, field="vendor_id", value="VND-0116", reason="r", evidence="e",
                            actor=CLERK)


def test_a_credit_note_reverses_the_original_coding_and_is_applied_in_a_payment(env, setup, root):
    conn, ref, policy, process = env
    original, _ = process("01_halvorsen_HAL-24871.pdf")
    wf.approve(conn, ref, policy, original, actor=MANAGER)
    wf.post(conn, ref, policy, original, actor=MANAGER)
    out = mocked_outcome(setup, root / "evaluation" / "fixtures" / "F01_credit_note_halvorsen.pdf")
    credit = wf.register_document(conn, origin="upload", filename="F01.pdf", sha256=out.intake.sha256,
                                  file_format="pdf", actor=CLERK)
    wf.record_extraction(conn, credit, out, actor=CLERK)
    ev = wf.validate(conn, ref, policy, credit, trigger="processing")
    assert ev.status == "pending_approval", [(r.control_id, r.explanation) for r in ev.results if r.blocking]
    assert ev.analysis.original_doc_id == original
    assert je_lines(conn, ev.draft_je) == [("1200", None, 0, 4700), ("2000", None, 4700, 0)]
    wf.approve(conn, ref, policy, credit, actor=MANAGER)
    wf.post(conn, ref, policy, credit, actor=MANAGER)
    assert_reconciles(conn)
    [payment] = wf.pay(conn, policy, [original, credit], actor=TREASURY, payment_date=AS_OF)
    assert one(conn, "SELECT amount_cents FROM payments WHERE payment_id = ?", payment) == 765500 - 4700
    assert one(conn, "SELECT status FROM invoices WHERE doc_id = ?", credit) == "applied"
    assert_reconciles(conn)


def test_a_credit_note_before_its_original_is_posted_is_held(env, setup, root):
    conn, ref, policy, process = env
    out = mocked_outcome(setup, root / "evaluation" / "fixtures" / "F01_credit_note_halvorsen.pdf")
    credit = wf.register_document(conn, origin="upload", filename="F01.pdf", sha256=out.intake.sha256,
                                  file_format="pdf", actor=CLERK)
    wf.record_extraction(conn, credit, out, actor=CLERK)
    ev = wf.validate(conn, ref, policy, credit, trigger="processing")
    assert ev.status == "exception" and ev.result("CTL-02").outcome == "fail"
