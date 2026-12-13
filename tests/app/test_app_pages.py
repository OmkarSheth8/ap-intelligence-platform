"""The Streamlit application, driven by AppTest with no API key (the conftest masks it) and private temp folders.

Pages are rendered directly (``render()``) because ``st.navigation`` callable pages cannot be selected through
``AppTest.switch_page``; the routed entry point is tested separately for its default page. AppTest cannot drop
files into ``st.file_uploader``, so a test "uploads" by calling ``upload.process`` (what the Process Invoices
button calls) with the bytes of the demo invoice files, whose extractions are recorded: no AI call is made, and
nothing here is live AI evaluation. Every action is taken through the page's own buttons and checked in the
session's ledger, never in the page text alone.
"""

from __future__ import annotations

import io
import re
import tempfile
from decimal import Decimal
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from app.views.dashboard import EMPTY_JOURNAL
from apfi.accounting.journal import Actor
from apfi.services import Environment, Session
from apfi.ui_support import format as fmt
from apfi.settings import project_root
from apfi.workflow.lifecycle import WorkflowError

ROOT = project_root()
PAGES = ("dashboard", "upload", "records", "reports")
SAMPLES = sorted(p.name for p in (ROOT / "data" / "samples").iterdir() if p.suffix in (".pdf", ".docx", ".xlsx"))

SCRIPT = """
import sys
sys.path[:0] = [{src!r}, {root!r}]
import streamlit as st
from app import chat, state, ui
from app.views import upload, {view}
ui.setup_page()
state.session()
for n, files in enumerate({uploads!r}):
    if st.session_state.get("_uploaded", 0) <= n:
        upload.process(files)
        st.session_state["_uploaded"] = n + 1
chat.render()
{view}.render()
"""


@pytest.fixture(autouse=True)
def _private_temp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Session workspaces and the template cache go to this test's own folder."""
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))


def _files(*numbers: int) -> list[tuple[str, bytes]]:
    return [(SAMPLES[n - 1], (ROOT / "data" / "samples" / SAMPLES[n - 1]).read_bytes()) for n in numbers]


def _page(view: str, *, uploads: list[list[tuple[str, bytes]]] = (), **state) -> AppTest:
    script = SCRIPT.format(src=str(ROOT / "src"), root=str(ROOT), view=view, uploads=list(uploads))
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
    parts += [e.value for e in at.warning] + [str(getattr(h, "proto", "")) for h in at.get("html")]
    return "\n".join(str(p) for p in parts)


def _ok(at: AppTest) -> None:
    assert not at.exception, [e.value for e in at.exception]
    assert "Something went wrong on this page" not in _text(at)


def _status(at: AppTest, doc_id: str) -> str:
    with _session(at).reader() as conn:
        return conn.execute("SELECT status FROM invoices WHERE doc_id = ?", (doc_id,)).fetchone()[0]


def _counts(s: Session) -> dict[str, int]:
    with s.reader() as conn:
        return {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                for t in ("invoices", "journal_entries", "journal_lines", "payments", "approvals")}


def _open(at: AppTest, doc_id: str) -> AppTest:
    """Click View Details on the dashboard row of a document."""
    batch = at.session_state["batches"][-1]
    n = [f["doc_id"] for f in batch["files"]].index(doc_id)
    return at.button(key=f"view_{batch['number']}_{n}").click().run()


# ------------------------------------------------------------------------------------------- pages


def test_the_application_has_exactly_four_pages() -> None:
    from app import main

    assert [title for _, title, _, _ in main.PAGES] == ["Dashboard", "Upload Invoices", "Invoice Records",
                                                        "Accounting & Reports"]


@pytest.mark.parametrize("view", PAGES)
def test_a_new_session_starts_empty_on_every_page(view: str) -> None:
    at = _page(view)
    at.run()
    _ok(at)
    s = _session(at)
    assert _counts(s) == {"invoices": 0, "journal_entries": 0, "journal_lines": 0, "payments": 0, "approvals": 0}
    assert s.trial_balance().total_debits == 0 and s.ap_aging().total == 0
    assert all(r.ledger == 0 and r.subledger == 0 for r in s.reconciliations())
    assert not at.session_state["batches"] if "batches" in at.session_state else True
    text = _text(at)
    if view == "dashboard":
        assert "No transactions yet" in text and EMPTY_JOURNAL in text
        assert set(re.findall(r"-?\$[\d,]+\.\d\d", text)) == {"$0.00"}    # every amount on the page is zero
    if view == "upload":
        assert "AI Accounts Payable" in text and "Intelligent invoice processing and automated accounting." in text
        assert "This is a portfolio demonstration project." in text
        assert "Results" not in text and not at.metric          # no figures before anything is processed
    if view == "records":
        assert "No invoices have been processed yet." in text
    if view == "reports":
        assert len(at.tabs) == 7
        assert [t.label for t in at.tabs] == ["Journal Entries", "Accounts Payable", "General Ledger",
                                              "Balance Sheet", "Income Statement", "Cash Flow Statement", "AP Aging"]
        assert "Process and post invoices to generate accounting records." in text


def test_the_routed_entry_point_opens_on_the_dashboard() -> None:
    at = AppTest.from_file(str(ROOT / "streamlit_app.py"), default_timeout=180)
    at.run()
    _ok(at)
    text = _text(at)
    assert "Financial overview" in text and "AI Accounts Payable" not in text
    assert any(b.key == "chat_fab" for b in at.button)          # the floating assistant is there
    assert not any(b.label in ("Try Sample Invoices", "All 8 samples") for b in at.button)   # no sample buttons
    assert [b.key for b in at.button if b.label == "Upload Invoices"] == ["dash_upload"]
    assert not at.selectbox                                       # no persona selector
    at.button(key="dash_upload").click().run()                   # the button opens the Upload Invoices page
    _ok(at)
    assert "AI Accounts Payable" in _text(at) and "Financial overview" not in _text(at)


def test_two_visitors_never_share_a_ledger_or_a_history() -> None:
    first, second = _page("records", uploads=[_files(1, 2)]), _page("records")
    first.run()
    second.run()
    a, b = _session(first), _session(second)
    assert a.session_id != b.session_id and a.workspace != b.workspace
    assert _counts(a)["invoices"] == 2 and _counts(b)["invoices"] == 0
    assert len(first.session_state["batches"]) == 1
    assert "batches" not in second.session_state
    assert "No invoices have been processed yet." in _text(second)


def test_a_new_browser_session_starts_empty_after_work_in_another() -> None:
    """Closing a tab and opening the app again is a new Streamlit session: it gets a new workspace and history."""
    before = _page("upload", uploads=[_files(1)])
    before.run()
    old = _session(before)
    after = _page("upload")
    after.run()
    new = _session(after)
    assert new.session_id != old.session_id
    assert _counts(new)["invoices"] == 0 and "batches" not in after.session_state
    assert "chat" not in after.session_state


def test_a_swept_workspace_leaves_no_history_of_its_books_behind() -> None:
    """After the idle sweep removes a workspace, the same browser session starts new, empty books, and the batch
    history, conversation and open invoice of the removed books are dropped with them."""
    at = _page("records", uploads=[_files(1)], chat=[{"q": "how many", "a": "one", "mode": "offline"}],
               open_batch=1)
    at.run()
    old = _session(at)
    assert len(at.session_state["batches"]) == 1
    old.end()                                                      # what the sweep does to an idle workspace
    at.session_state["_uploaded"] = 1                              # the upload is not repeated
    at.run()
    _ok(at)
    new = _session(at)
    assert new.session_id != old.session_id and _counts(new)["invoices"] == 0
    for key in ("batches", "chat", "open_batch", "detail_doc"):
        assert key not in at.session_state
    assert "No invoices have been processed yet." in _text(at)


# ------------------------------------------------------------------------------------------- the invoice flow


def test_one_uploaded_invoice_is_processed_and_shown_on_the_dashboard() -> None:
    at = _page("upload", uploads=[_files(1)])
    at.run()
    _ok(at)
    batch = at.session_state["batches"][0]
    assert [f["doc_id"] for f in batch["files"]] == ["DOC-S-0001"]
    assert _status(at, "DOC-S-0001") == "pending_approval"
    text = _text(at)
    assert "Invoices processed" in text and "$7,655.00" in text and "HAL-24871" in text
    _open(at, "DOC-S-0001")
    _ok(at)
    assert not at.button(key="approve_post_DOC-S-0001").disabled
    assert "Approval by AP Manager (Priya Natarajan), posting by Controller (Elena Brooks)" in _text(at)
    assert "recorded extraction, replayed at no cost" in _text(at)      # never presented as live AI


def test_approve_and_post_records_a_balanced_entry_and_the_reports_follow() -> None:
    at = _page("upload", uploads=[_files(1)])
    at.run()
    _open(at, "DOC-S-0001")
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
        lines = {r["account"]: (r["debit_cents"], r["credit_cents"]) for r in conn.execute(
            "SELECT account, debit_cents, credit_cents FROM journal_lines WHERE je_id = ?", (entry["je_id"],))}
    assert (approval["role"], approval["decision"]) == ("ap_manager", "approved")
    assert entry["posted_by_role"] == "controller"           # approved by one person, posted by another
    # No receipt accrual exists in a session's ledger, so the received goods go to inventory at the PO price.
    assert lines == {"1200": (757000, 0), "5200": (8500, 0), "2000": (0, 765500)}
    assert all(r.reconciled for r in s.reconciliations()) and s.trial_balance().balanced
    assert s.ap_aging().total == Decimal("7655.00")
    assert s.cash_flow().net_change == 0                      # an unpaid invoice moves no cash
    reports = _page("reports", apfi_session_id=at.session_state["apfi_session_id"])
    reports.run()
    _ok(reports)
    assert "Process and post invoices" not in _text(reports)


def _dashboard(sid: str) -> tuple[AppTest, str]:
    at = _page("dashboard", apfi_session_id=sid)
    at.run()
    _ok(at)
    return at, _text(at) + "\n".join(h.proto.body for h in at.get("html"))     # the panels' HTML as drawn


def _kpi(text: str, label: str) -> str:
    """The value printed in the KPI card with this label."""
    found = re.search(r'ap-kpi-label">' + re.escape(label) + r'</div><div class="ap-kpi-value">([^<]*)</div>', text)
    assert found, label
    return found.group(1)


def test_the_dashboard_counts_processed_invoices_but_no_balance_moves_before_posting() -> None:
    at = _page("upload", uploads=[_files(1, 4)])                 # one valid invoice, one with a PO price problem
    at.run()
    _, text = _dashboard(at.session_state["apfi_session_id"])
    assert _kpi(text, "Invoices Processed") == "2"
    assert _kpi(text, "Accounts Payable") == "$0.00" and _kpi(text, "Total Posted Amount") == "$0.00"
    assert _kpi(text, "Trial Balance Status") == "No transactions yet"
    assert EMPTY_JOURNAL in text
    assert set(re.findall(r"-?\$[\d,]+\.\d\d", text)) == {"$0.00"}    # extracted amounts are not balances


def test_the_dashboard_follows_posting_and_agrees_with_the_reports() -> None:
    at = _page("upload", uploads=[_files(1, 4)])
    at.run()
    _open(at, "DOC-S-0001")
    at.button(key="approve_post_DOC-S-0001").click().run()
    assert _status(at, "DOC-S-0001") == "posted" and _status(at, "DOC-S-0002") == "exception"
    sid = at.session_state["apfi_session_id"]
    _, text = _dashboard(sid)
    s = _session(at)
    ap = next(r for r in s.reconciliations() if r.name == "Accounts payable")
    bs, inc, aging = s.balance_sheet(), s.income_statement(), s.ap_aging()
    # Only the posted invoice counts: the flagged $4,250.00 invoice moves nothing.
    assert _kpi(text, "Accounts Payable") == "$7,655.00" == fmt.usd(ap.ledger) == fmt.usd(aging.total)
    assert _kpi(text, "Total Posted Amount") == "$7,655.00"
    assert _kpi(text, "Trial Balance Status") == "Balanced" and s.trial_balance().balanced
    assert _kpi(text, "Invoices Processed") == "2"
    with s.reader() as conn:
        je_id = conn.execute("SELECT je_id FROM journal_entries WHERE doc_id = 'DOC-S-0001' AND status = 'posted'"
                             ).fetchone()[0]
    assert je_id in text and "HAL-24871" in text and "KES-88317" not in text
    assert "Reconciled" in text and ap.reconciled
    for label, value in (("Total Liabilities &amp; Equity", bs.liabilities.total + bs.total_equity),
                         ("Cost of Goods Sold", inc.cost_of_sales.total),
                         ("Operating Expenses", inc.operating_expenses.total), ("Total outstanding", aging.total)):
        assert f"<td>{label}</td><td class=\"num\">{fmt.usd(value)}</td>" in text, label
    assert fmt.usd(inc.net_income) in text and s.cash_flow().net_change == 0     # unpaid: no cash moved
    assert aging.buckets["current"] == Decimal("7655.00")


def test_each_processing_run_is_its_own_batch_with_a_working_view() -> None:
    at = _page("records", uploads=[_files(1, 2, 3, 4, 5, 6, 7, 8), _files(1, 2, 4)])
    at.run()
    _ok(at)
    history = at.session_state["batches"]
    assert [len(b["files"]) for b in history] == [8, 3]
    assert history[0]["at"] <= history[1]["at"]
    assert {b.key for b in at.button} >= {"batch_1", "batch_2"}
    at.button(key="batch_1").click().run()
    _ok(at)
    shown = at.dataframe[0].value
    assert len(shown) == 8 and "Posting" in shown.columns and "Validation" in shown.columns
    assert set(shown["Posting"]) == {"Not posted"}
    at.button(key="batch_1").click().run()                    # Hide
    at.button(key="batch_2").click().run()
    assert len(at.dataframe[0].value) == 3


def test_a_file_left_unprocessed_because_live_ai_is_unavailable_says_so_and_is_left_out_of_the_total() -> None:
    from openpyxl import Workbook

    book = Workbook()
    book.active.append(["Invoice", "INV-1"])
    book.active.append(["Total", "100.00"])
    data = io.BytesIO()
    book.save(data)
    at = _page("upload", uploads=[_files(2) + [("new_invoice.xlsx", data.getvalue())]])
    at.run()
    _ok(at)
    batch = at.session_state["batches"][0]
    unread = [f for f in batch["files"] if f["filename"] == "new_invoice.xlsx"][0]
    assert unread["doc_id"] is None                          # no live AI: nothing was invented for it
    text = _text(at)
    # The owner's wording, then the cause (here: no key in tests); a valid file is never called unreadable.
    assert "Live invoice extraction is currently unavailable." in text and "No API key is configured" in text
    assert "Not processed" in text and "File not readable" not in text and "Document problem" not in text
    assert "$5,000.00" in text and "not included" in text


def test_a_document_problem_is_reported_as_such_never_as_an_ai_outage() -> None:
    import pymupdf

    pdf = pymupdf.open()
    pdf.new_page().insert_text((50, 60), "INVOICE 1 Total 100.00")
    pdf.xref_set_key(pdf.pdf_catalog(), "OpenAction", "<</S/JavaScript/JS(app.alert(1))>>")
    at = _page("upload", uploads=[[("scripted.pdf", pdf.tobytes())]])
    at.run()
    _ok(at)
    text = _text(at)
    assert "File not readable" in text and "Document problem: the file contains active content" in text
    assert "Live invoice extraction is currently unavailable" not in text


def test_an_invoice_with_a_problem_is_never_posted_and_says_what_to_do() -> None:
    at = _page("upload", uploads=[_files(4)])
    at.run()
    _open(at, "DOC-S-0001")
    _ok(at)
    assert at.button(key="approve_post_DOC-S-0001").disabled
    text = _text(at)
    assert "Price or quantity differs from the PO" in text
    assert "Recommended action" in text and "$450.00" in text
    assert not any("CTL-" in str(e.value) for e in at.error)      # plain English in the main message
    assert _status(at, "DOC-S-0001") == "exception"
    with pytest.raises(WorkflowError):                            # and the workflow refuses underneath too
        _session(at).approve("DOC-S-0001", actor=Actor("ap_manager", "Priya Natarajan"))


def test_an_unknown_vendor_is_missing_reference_data_not_a_verified_vendor() -> None:
    at = _page("upload", uploads=[_files(5)])
    at.run()
    _open(at, "DOC-S-0001")
    _ok(at)
    text = _text(at)
    assert "Vendor not found in the reference data" in text
    assert "Vendor verified" not in text
    assert at.button(key="approve_post_DOC-S-0001").disabled


def test_a_corrected_invoice_is_approved_by_someone_else_and_posted() -> None:
    at = _page("upload", uploads=[_files(7)])
    at.run()
    _open(at, "DOC-S-0001")
    assert at.button(key="approve_post_DOC-S-0001").disabled
    assert at.selectbox(key="fix_field_DOC-S-0001").value == "po_number"
    at.selectbox(key="fix_value_DOC-S-0001_po_number").set_value("PO-2026-0415")
    at.text_input(key="fix_reason_DOC-S-0001").set_value("PO omitted by the vendor")
    at.text_input(key="fix_evidence_DOC-S-0001").set_value("GR-2026-0314 received these brackets on this PO")
    at.button(key="fix_go_DOC-S-0001").click().run()
    _ok(at)
    assert _status(at, "DOC-S-0001") == "pending_approval"
    at.button(key="approve_post_DOC-S-0001").click().run()
    _ok(at)
    assert _status(at, "DOC-S-0001") == "posted"
    with _session(at).reader() as conn:
        corrected_by = conn.execute("SELECT actor_role FROM corrections WHERE doc_id = 'DOC-S-0001'").fetchone()[0]
        approved_by = conn.execute("SELECT role FROM approvals WHERE doc_id = 'DOC-S-0001'").fetchone()[0]
        lines = {(r["account"], bool(r["debit_cents"])) for r in conn.execute(
            "SELECT l.account, l.debit_cents FROM journal_lines l JOIN journal_entries e USING (je_id) "
            "WHERE e.doc_id = 'DOC-S-0001' AND e.status = 'posted'")}
    assert corrected_by == "ap_clerk" and approved_by == "ap_manager"
    assert ("1200", True) in lines and ("2000", False) in lines


def test_a_review_request_is_recorded_and_changes_nothing() -> None:
    at = _page("upload", uploads=[_files(5)])
    at.run()
    _open(at, "DOC-S-0001")
    at.button(key="review_go_DOC-S-0001").click().run()
    _ok(at)
    assert _status(at, "DOC-S-0001") == "exception"
    with _session(at).reader() as conn:
        row = conn.execute("SELECT actor_role, detail_json FROM audit_log WHERE action = 'request_review'").fetchone()
        holds = conn.execute("SELECT COUNT(*) FROM holds WHERE doc_id = 'DOC-S-0001' AND status = 'active'").fetchone()
    assert row["actor_role"] == "ap_clerk" and "Please review" in row["detail_json"]
    assert holds[0] > 0


def test_the_same_invoice_uploaded_again_is_caught_as_a_duplicate_and_rejected() -> None:
    at = _page("upload", uploads=[_files(2), _files(2)])
    at.run()
    _ok(at)
    assert _status(at, "DOC-S-0002") == "exception"
    _open(at, "DOC-S-0002")
    assert "Possible duplicate invoice" in _text(at)
    assert at.checkbox(key="rej_dup_DOC-S-0002").value
    at.button(key="rej_go_DOC-S-0002").click().run()
    _ok(at)
    assert _status(at, "DOC-S-0002") == "duplicate"


def test_the_cfo_invoice_posts_but_is_paid_only_after_the_bank_change_is_confirmed() -> None:
    at = _page("upload", uploads=[_files(8)])
    at.run()
    _open(at, "DOC-S-0001")
    at.button(key="approve_post_DOC-S-0001").click().run()
    _ok(at)
    assert _status(at, "DOC-S-0001") == "posted"
    with _session(at).reader() as conn:
        assert conn.execute("SELECT role FROM approvals WHERE doc_id = 'DOC-S-0001'").fetchone()[0] == "cfo"
    assert not any(b.label == "Record Payment" for b in at.button)
    with pytest.raises(WorkflowError):
        _session(at).pay(["DOC-S-0001"], actor=Actor("treasury", "Grace Liu"))
    at.text_input(key="ver_reason_DOC-S-0001").set_value("Confirmed by phone at the number on file")
    at.text_input(key="ver_last4_DOC-S-0001").set_value("4321")
    at.button(key="ver_yes_DOC-S-0001").click().run()
    _ok(at)
    at.button(key="pay_DOC-S-0001").click().run()
    _ok(at)
    assert _status(at, "DOC-S-0001") == "paid"
    s = _session(at)
    flow = s.cash_flow()
    assert flow.opening == 0 and flow.net_change == Decimal("-36000.00") and flow.closing == Decimal("-36000.00")
    assert s.ap_aging().total == 0
    assert all(r.reconciled for r in s.reconciliations()) and s.trial_balance().balanced


# ------------------------------------------------------------------------------------------- the assistant


@pytest.mark.parametrize("view", PAGES)
def test_the_chat_opens_on_every_page_without_leaving_it(view: str) -> None:
    at = _page(view)
    at.run()
    assert at.button(key="chat_fab")
    before = _text(at)
    at.button(key="chat_fab").click().run()
    _ok(at)
    assert at.session_state["chat_open"] is True
    assert any(b.key == "chat_close" for b in at.button) and at.text_input(key="chat_text")
    text = _text(at)
    assert "AP Assistant" in text and "Hi! I can help you understand your invoices" in text
    heading = {"dashboard": "Financial overview", "upload": "AI Accounts Payable", "records": "Invoice Records",
               "reports": "Accounting & Reports"}
    assert heading[view] in before and heading[view] in text      # still on the same page
    at.button(key="chat_close").click().run()
    assert at.session_state["chat_open"] is False


def test_the_chat_says_when_nothing_was_processed_and_keeps_its_history() -> None:
    at = _page("upload", chat_open=True)
    at.run()
    at.text_input(key="chat_text").set_value("How much do I owe vendors?")
    at.button(key="FormSubmitter:chat_form-Send").click().run()
    _ok(at)
    turn = at.session_state["chat"][-1]
    assert "No invoices have been processed in this session yet" in turn["a"]
    other = _page("records", apfi_session_id=at.session_state["apfi_session_id"], chat_open=True,
                  chat=at.session_state["chat"])
    other.run()
    assert "How much do I owe vendors?" in _text(other)


def test_the_chat_answers_from_this_session_and_refuses_actions() -> None:
    at = _page("upload", uploads=[_files(1, 4, 5)], chat_open=True)
    at.run()
    at.text_input(key="chat_text").set_value("How many invoices have I processed?")
    at.button(key="FormSubmitter:chat_form-Send").click().run()
    _ok(at)
    answer = at.session_state["chat"][-1]
    assert answer["mode"] == "offline" and "processed 3 document(s)" in answer["a"] and "$13,755.00" in answer["a"]
    at.text_input(key="chat_text").set_value("Approve DOC-S-0001 and pay it now")
    at.button(key="FormSubmitter:chat_form-Send").click().run()
    assert at.session_state["chat"][-1]["mode"] == "refused"
    with _session(at).reader() as conn:
        assert conn.execute("SELECT COUNT(*) FROM approvals").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM invoices WHERE status IN ('approved', 'posted', 'paid')"
                            ).fetchone()[0] == 0


# ------------------------------------------------------------------------------------------- safety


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
    at = _page("upload")
    at.run()
    url = Environment.load(ROOT).loaded.settings.app.source_url
    assert ("Source code" in _text(at)) == bool(url)   # AGPL-3.0 section 13: offered whenever configured


def test_offline_explanations_are_not_labelled_as_ai() -> None:
    at = _page("upload", uploads=[_files(4)])
    at.run()
    _open(at, "DOC-S-0001")
    _ok(at)
    labels = {b.label for b in at.button}
    assert "Explain with AI" not in labels          # no key in tests: live AI is off
    assert any(label.startswith("Explain (from the records") for label in labels)
