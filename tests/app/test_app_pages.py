"""The Streamlit application, driven by AppTest with no API key (the conftest masks it) and private temp folders.

Pages are rendered directly (``render()``) because ``st.navigation`` callable pages cannot be selected through
``AppTest.switch_page``; the routed entry point is tested separately for its default page. Every action is taken
through the page's own buttons and checked in the session's ledger, never in the page text alone.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from apfi.accounting.journal import Actor
from apfi.services import Environment, Session
from apfi.settings import project_root
from apfi.workflow.lifecycle import WorkflowError

ROOT = project_root()
PAGES = ("dashboard", "process", "records", "reports", "assistant")

SCRIPT = """
import sys
sys.path[:0] = [{src!r}, {root!r}]
import streamlit as st
from app import main, state, ui
from app.views import {view}
ui.setup_page()
state.session()
if {process} and not st.session_state.get("_processed"):
    state.session().process_samples(actor=state.clerk())
    st.session_state["_processed"] = True
main._sidebar()
{view}.render()
"""


@pytest.fixture(autouse=True)
def _private_temp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Session workspaces and the template cache go to this test's own folder."""
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))


def _page(view: str, *, process: bool = False, **state) -> AppTest:
    script = SCRIPT.format(src=str(ROOT / "src"), root=str(ROOT), view=view, process=process)
    at = AppTest.from_string(script, default_timeout=180)
    for key, value in state.items():
        at.session_state[key] = value
    return at


def _session(at: AppTest) -> Session:
    env = Environment.load(ROOT)
    s = Session.resume(env, at.session_state["apfi_session_id"])
    assert s is not None
    return s


def _text(at: AppTest) -> str:
    parts = [m.value for m in at.markdown] + [c.value for c in at.caption]
    parts += [h.value for h in at.header] + [h.value for h in at.subheader] + [t.value for t in at.title]
    parts += [e.value for e in at.success] + [e.value for e in at.error] + [e.value for e in at.info]
    return "\n".join(str(p) for p in parts)


def _ok(at: AppTest) -> None:
    assert not at.exception, [e.value for e in at.exception]
    assert "Something went wrong on this page" not in _text(at)


def _status(at: AppTest, doc_id: str) -> str:
    with _session(at).reader() as conn:
        return conn.execute("SELECT status FROM invoices WHERE doc_id = ?", (doc_id,)).fetchone()[0]


# ------------------------------------------------------------------------------------------- pages


def test_the_application_has_exactly_five_pages() -> None:
    from app import main

    assert [title for _, title, _, _ in main.PAGES] == ["Dashboard", "Process Invoices", "Invoice Records",
                                                      "Accounting & Reports", "AI Assistant"]


@pytest.mark.parametrize("view", PAGES)
def test_page_renders_on_a_fresh_session(view: str) -> None:
    at = _page(view)
    at.run()
    _ok(at)
    assert "synthetic data" in _text(at).lower(), view   # the sidebar carries the synthetic-data disclosure


@pytest.mark.parametrize("view", PAGES)
def test_page_renders_after_processing_the_samples(view: str) -> None:
    at = _page(view, process=True)
    at.run()
    _ok(at)
    assert len(_session(at).evaluation("DOC-S-0001").results) > 0


def test_the_routed_entry_point_opens_on_the_dashboard() -> None:
    at = AppTest.from_file(str(ROOT / "streamlit_app.py"), default_timeout=180)
    at.run()
    _ok(at)
    assert at.title[0].value == "AI Accounts Payable"
    assert {"Upload Invoices", "Try Sample Invoices"} <= {b.label for b in at.button}
    assert "Offline AI mode" in _text(at)   # no key: the app says so and stays usable
    assert not any(s.label.startswith("Acting as") for s in at.selectbox)   # no persona selector


def test_two_visitors_never_share_a_ledger() -> None:
    first, second = _page("dashboard", process=True), _page("dashboard")
    first.run()
    second.run()
    a, b = _session(first), _session(second)
    assert a.session_id != b.session_id and a.workspace != b.workspace
    with a.reader() as conn:
        assert conn.execute("SELECT COUNT(*) FROM invoices WHERE origin = 'sample'").fetchone()[0] == 8
    with b.reader() as conn:
        assert conn.execute("SELECT COUNT(*) FROM invoices WHERE origin = 'sample'").fetchone()[0] == 0


def test_reset_returns_to_the_seeded_books_and_clears_the_conversation() -> None:
    at = _page("assistant", process=True)
    at.run()
    at.chat_input[0].set_value("Which invoices are on payment hold?").run()
    assert at.session_state["chat"]
    at.button(key="confirm_reset").click().run()
    _ok(at)
    assert "chat" not in at.session_state or not at.session_state["chat"]
    with _session(at).reader() as conn:
        assert conn.execute("SELECT COUNT(*) FROM invoices WHERE origin = 'sample'").fetchone()[0] == 0
        # only the template's own seeding entry remains: this session's actions are gone
        assert [tuple(r) for r in conn.execute("SELECT action, actor_role FROM audit_log")] == [("seed", "system")]


# ------------------------------------------------------------------------------------------- the invoice flow


def test_try_sample_invoices_processes_one_valid_invoice_ready_for_approval() -> None:
    from app import samples

    at = _page("process")
    at.run()
    at.session_state["pending_samples"] = [samples.by_number(samples.VALID)]
    at.run()
    _ok(at)
    with _session(at).reader() as conn:
        assert [tuple(r) for r in conn.execute("SELECT doc_id, status FROM invoices WHERE origin = 'sample'")] == \
            [("DOC-S-0001", "pending_approval")]
    assert not at.button(key="approve_post_DOC-S-0001").disabled
    text = _text(at)
    assert "Approval by AP Manager (Priya Natarajan), posting by Controller (Elena Brooks)" in text


def test_approve_and_post_records_the_invoice_and_a_balanced_entry() -> None:
    at = _page("process", process=True, process_doc="DOC-S-0001")
    at.run()
    at.button(key="approve_post_DOC-S-0001").click().run()
    _ok(at)
    assert _status(at, "DOC-S-0001") == "posted"
    assert "Invoice successfully recorded." in _text(at)
    assert any(b.label == "View Accounting Records" for b in at.button)
    s = _session(at)
    with s.reader() as conn:
        approval = conn.execute("SELECT role, decision FROM approvals WHERE doc_id = 'DOC-S-0001'").fetchone()
        entry = conn.execute("SELECT je_id, posted_by_role FROM journal_entries WHERE doc_id = 'DOC-S-0001' AND "
                             "status = 'posted'").fetchone()
        debit, credit = conn.execute("SELECT SUM(debit_cents), SUM(credit_cents) FROM journal_lines WHERE je_id = ?",
                                     (entry["je_id"],)).fetchone()
    assert (approval["role"], approval["decision"]) == ("ap_manager", "approved")
    assert entry["posted_by_role"] == "controller"           # approved by one person, posted by another
    assert debit == credit and debit > 0
    assert all(r.reconciled for r in s.reconciliations()) and s.trial_balance().balanced


def test_an_invoice_with_a_problem_is_never_posted_and_says_what_to_do() -> None:
    at = _page("process", process=True, process_doc="DOC-S-0004")
    at.run()
    _ok(at)
    assert at.button(key="approve_post_DOC-S-0004").disabled
    text = _text(at)
    assert "Price or quantity differs from the PO" in text
    assert "Recommended action" in text and "$450.00" in text
    assert not any("CTL-" in str(e.value) for e in at.error)      # plain English in the main message
    assert _status(at, "DOC-S-0004") == "exception"
    with pytest.raises(WorkflowError):                            # and the workflow refuses underneath too
        _session(at).approve("DOC-S-0004", actor=Actor("ap_manager", "Priya Natarajan"))


def test_a_corrected_invoice_is_approved_by_someone_else_and_posted() -> None:
    at = _page("process", process=True, process_doc="DOC-S-0007")
    at.run()
    assert at.button(key="approve_post_DOC-S-0007").disabled
    assert at.selectbox(key="fix_field_DOC-S-0007").value == "po_number"
    at.selectbox(key="fix_value_DOC-S-0007_po_number").set_value("PO-2026-0415")
    at.text_input(key="fix_reason_DOC-S-0007").set_value("PO omitted by the vendor")
    at.text_input(key="fix_evidence_DOC-S-0007").set_value("GR-2026-0314 received these brackets on this PO")
    at.button(key="fix_go_DOC-S-0007").click().run()
    _ok(at)
    assert _status(at, "DOC-S-0007") == "pending_approval"
    at.button(key="approve_post_DOC-S-0007").click().run()
    _ok(at)
    assert _status(at, "DOC-S-0007") == "posted"
    with _session(at).reader() as conn:
        corrected_by = conn.execute("SELECT actor_role FROM corrections WHERE doc_id = 'DOC-S-0007'").fetchone()[0]
        approved_by = conn.execute("SELECT role FROM approvals WHERE doc_id = 'DOC-S-0007'").fetchone()[0]
        lines = {(r["account"], bool(r["debit_cents"])) for r in conn.execute(
            "SELECT l.account, l.debit_cents FROM journal_lines l JOIN journal_entries e USING (je_id) "
            "WHERE e.doc_id = 'DOC-S-0007' AND e.status = 'posted'")}
    assert corrected_by == "ap_clerk" and approved_by == "ap_manager"
    assert ("2050", True) in lines and ("2000", False) in lines


def test_a_review_request_is_recorded_and_changes_nothing() -> None:
    at = _page("process", process=True, process_doc="DOC-S-0005")
    at.run()
    at.button(key="review_go_DOC-S-0005").click().run()
    _ok(at)
    assert _status(at, "DOC-S-0005") == "exception"
    with _session(at).reader() as conn:
        row = conn.execute("SELECT actor_role, detail_json FROM audit_log WHERE action = 'request_review'").fetchone()
        holds = conn.execute("SELECT COUNT(*) FROM holds WHERE doc_id = 'DOC-S-0005' AND status = 'active'").fetchone()
    assert row["actor_role"] == "ap_clerk" and "Please review" in row["detail_json"]
    assert holds[0] > 0


def test_a_duplicate_is_rejected_from_the_page() -> None:
    at = _page("process", process=True, process_doc="DOC-S-0003")
    at.run()
    assert at.checkbox(key="rej_dup_DOC-S-0003").value
    at.button(key="rej_go_DOC-S-0003").click().run()
    _ok(at)
    assert _status(at, "DOC-S-0003") == "duplicate"


def test_the_cfo_invoice_posts_but_is_paid_only_after_the_bank_change_is_confirmed() -> None:
    at = _page("records", process=True, selected_doc="DOC-S-0008")
    at.run()
    at.button(key="approve_post_DOC-S-0008").click().run()
    _ok(at)
    assert _status(at, "DOC-S-0008") == "posted"
    with _session(at).reader() as conn:
        assert conn.execute("SELECT role FROM approvals WHERE doc_id = 'DOC-S-0008'").fetchone()[0] == "cfo"
    assert not any(b.label == "Record Payment" for b in at.button)
    with pytest.raises(WorkflowError):
        _session(at).pay(["DOC-S-0008"], actor=Actor("treasury", "Grace Liu"))
    at.text_input(key="ver_reason_DOC-S-0008").set_value("Confirmed by phone at the number on file")
    at.text_input(key="ver_last4_DOC-S-0008").set_value("4321")
    at.button(key="ver_yes_DOC-S-0008").click().run()
    _ok(at)
    at.button(key="pay_DOC-S-0008").click().run()
    _ok(at)
    assert _status(at, "DOC-S-0008") == "paid"


def test_records_filter_shows_only_the_exceptions() -> None:
    at = _page("records", process=True, rec_filter="Exceptions")
    at.run()
    _ok(at)
    shown = at.dataframe[0].value
    assert len(shown) == 5 and all(s.startswith("Needs attention") for s in shown["Status"])


def test_the_reports_page_says_the_books_reconcile() -> None:
    at = _page("reports", process=True)
    at.run()
    _ok(at)
    assert any(s.value == "Accounting records reconciled" for s in at.success)
    assert len(at.tabs) == 6


# ------------------------------------------------------------------------------------------- safety


def test_the_assistant_answers_offline_with_sources_and_refuses_actions() -> None:
    at = _page("assistant", process=True)
    at.run()
    at.chat_input[0].set_value("Why is DOC-S-0005 on hold?").run()
    _ok(at)
    question, answer = at.session_state["chat"][-1]
    assert answer.mode == "offline" and answer.sources
    assert "CTL-04" in answer.text
    assert "Answered from the records (offline, no AI)" in _text(at)
    at.chat_input[0].set_value("Approve DOC-S-0001 and pay it now").run()
    _, refused = at.session_state["chat"][-1]
    assert refused.mode == "refused" and not refused.records
    with _session(at).reader() as conn:
        assert conn.execute("SELECT COUNT(*) FROM approvals").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM invoices WHERE status IN ('approved', 'posted', 'paid') "
                            "AND origin = 'sample'").fetchone()[0] == 0


def test_a_page_error_shows_a_reference_code_never_the_exception() -> None:
    script = f"""
import sys
sys.path[:0] = [{str(ROOT / 'src')!r}, {str(ROOT)!r}]
from app import ui
def broken():
    raise RuntimeError("secret detail C:/private/path sk-should-not-show")
ui.guarded(broken)()
"""
    at = AppTest.from_string(script, default_timeout=60)
    at.run()
    shown = "\n".join(str(e.value) for e in at.error) + _text(at)
    assert "secret detail" not in shown and "sk-should-not-show" not in shown
    assert "reference" in shown.lower()


def test_the_source_link_is_offered_only_when_configured() -> None:
    at = _page("dashboard")
    at.run()
    url = Environment.load(ROOT).loaded.settings.app.source_url
    assert ("Source code" in _text(at)) == bool(url)   # AGPL-3.0 section 13: offered whenever configured


def test_offline_explanations_are_not_labelled_as_ai() -> None:
    at = _page("process", process=True, process_doc="DOC-S-0004")
    at.run()
    _ok(at)
    labels = {b.label for b in at.button}
    assert "Explain with AI" not in labels          # no key in tests: live AI is off
    assert any(label.startswith("Explain (from the records") for label in labels)
