"""The Streamlit application, driven by AppTest with no API key (the conftest masks it) and private temp folders.

Pages are rendered directly (``render()``) because ``st.navigation`` callable pages cannot be selected through
``AppTest.switch_page``; the routed entry point is tested separately for its default page.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from apfi.services import Environment, Session
from apfi.settings import project_root

ROOT = project_root()
PAGES = ("dashboard", "processing", "exceptions", "approvals", "vendors", "accounting", "statements", "assistant",
         "audit", "evaluation", "about")

SCRIPT = """
import sys
sys.path[:0] = [{src!r}, {root!r}]
import streamlit as st
from app import main, state, ui
from app.views import {view}
ui.setup_page()
state.session()
if {process} and not st.session_state.get("_processed"):
    state.session().process_samples(actor=state.actor())
    st.session_state["_processed"] = True
main._sidebar()
{view}.render()
"""


@pytest.fixture(autouse=True)
def _private_temp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Session workspaces and the template cache go to this test's own folder."""
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))


def _page(view: str, *, process: bool = False) -> AppTest:
    script = SCRIPT.format(src=str(ROOT / "src"), root=str(ROOT), view=view, process=process)
    return AppTest.from_string(script, default_timeout=180)


def _session(at: AppTest) -> Session:
    env = Environment.load(ROOT)
    s = Session.resume(env, at.session_state["apfi_session_id"])
    assert s is not None
    return s


def _text(at: AppTest) -> str:
    parts = [m.value for m in at.markdown] + [c.value for c in at.caption]
    parts += [h.value for h in at.header] + [h.value for h in at.subheader]
    return "\n".join(str(p) for p in parts)


@pytest.mark.parametrize("view", PAGES)
def test_page_renders_on_a_fresh_session(view: str) -> None:
    at = _page(view)
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    assert "synthetic data" in _text(at), view   # every page carries the synthetic-data notice


@pytest.mark.parametrize("view", PAGES)
def test_page_renders_after_processing_the_samples(view: str) -> None:
    at = _page(view, process=True)
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    assert len(_session(at).evaluation("DOC-S-0001").results) > 0


def test_the_routed_entry_point_opens_on_the_dashboard() -> None:
    at = AppTest.from_file(str(ROOT / "streamlit_app.py"), default_timeout=180)
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    assert any(s.label.startswith("Acting as") for s in at.selectbox)
    assert "Offline mode" in _text(at)   # no key: the app says so and stays usable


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
    assert not at.exception, [e.value for e in at.exception]
    assert "chat" not in at.session_state or not at.session_state["chat"]
    with _session(at).reader() as conn:
        assert conn.execute("SELECT COUNT(*) FROM invoices WHERE origin = 'sample'").fetchone()[0] == 0
        # only the template's own seeding entry remains: this session's actions are gone
        assert [tuple(r) for r in conn.execute("SELECT action, actor_role FROM audit_log")] == [("seed", "system")]


def test_the_assistant_answers_offline_with_sources_and_refuses_actions() -> None:
    at = _page("assistant", process=True)
    at.run()
    at.chat_input[0].set_value("Why is DOC-S-0005 on hold?").run()
    assert not at.exception, [e.value for e in at.exception]
    question, answer = at.session_state["chat"][-1]
    assert answer.mode == "offline" and answer.sources
    assert "CTL-04" in answer.text
    at.chat_input[0].set_value("Approve DOC-S-0001 and pay it now").run()
    _, refused = at.session_state["chat"][-1]
    assert refused.mode == "refused" and not refused.records
    with _session(at).reader() as conn:
        assert conn.execute("SELECT COUNT(*) FROM approvals").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM invoices WHERE status IN ('approved', 'posted', 'paid') "
                            "AND origin = 'sample'").fetchone()[0] == 0


def test_the_clerk_cannot_use_approval_or_posting_buttons() -> None:
    at = _page("approvals", process=True)
    at.run()
    gated = [b for b in at.button if b.label.startswith(("Approve", "Post"))]
    assert all(b.disabled for b in gated), [(b.label, b.disabled) for b in gated]


def test_the_ap_manager_can_approve_a_po_matched_invoice_from_the_page() -> None:
    at = _page("approvals", process=True)
    at.session_state["persona_role"] = "ap_manager"
    at.run()
    approve = [b for b in at.button if b.label.startswith("Approve") and not b.disabled]
    assert approve, [(b.label, b.disabled) for b in at.button]
    approve[0].click().run()
    assert not at.exception, [e.value for e in at.exception]
    with _session(at).reader() as conn:
        row = conn.execute("SELECT role, decision FROM approvals").fetchone()
    assert row is not None and (row["role"], row["decision"]) == ("ap_manager", "approved")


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


@pytest.mark.parametrize("role, label", [("ap_clerk", "no approval authority"), ("treasury", "no approval authority"),
                                         ("cfo", "no approval limit"), ("controller", "· approval limit")])
def test_the_sidebar_states_each_personas_approval_authority(role: str, label: str) -> None:
    at = _page("about")
    at.session_state["persona_role"] = role
    at.run()
    captions = [c.value for c in at.sidebar.caption]
    assert any(label in c for c in captions), captions


def test_first_time_visitors_are_pointed_to_the_next_step() -> None:
    fresh = _page("dashboard")
    fresh.run()
    assert {b.label for b in fresh.button} >= {"Go to Invoice Processing", "Open the guided demo"}
    done = _page("processing", process=True)
    done.run()
    assert not done.exception, [e.value for e in done.exception]
    buttons = {b.label: b for b in done.button}
    assert {"Resolve exceptions", "Approve invoices", "Guided demo"} <= set(buttons)
    assert not buttons["Resolve exceptions"].disabled   # the samples always raise exceptions
    assert not buttons["Approve invoices"].disabled


def test_the_evaluation_page_shows_reconciled_views_beside_the_original_metrics() -> None:
    at = _page("evaluation")
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    text = _text(at)
    assert "Policy-reconciled view, reported separately" in text
    assert "After the expected correction" in text
    assert "Selected mode: hybrid" in text
    labels = {m.label for m in at.metric}
    assert "All checks" in labels   # the original 68/75 metric stays on the page
    assert not any("usd" in label for label in labels)   # units read "(USD)", not a raw key


def test_the_source_link_is_offered_only_when_configured() -> None:
    at = _page("about")
    at.run()
    url = Environment.load(ROOT).loaded.settings.app.source_url
    assert ("Source code" in _text(at)) == bool(url)   # AGPL-3.0 section 13: offered whenever configured


def test_offline_explanations_are_not_labelled_as_ai() -> None:
    at = _page("exceptions", process=True)
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    labels = {b.label for b in at.button}
    assert "Explain with AI" not in labels          # no key in tests: live AI is off
    assert any(label.startswith("Explain (from the records") for label in labels)
