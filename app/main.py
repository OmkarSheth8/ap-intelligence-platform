"""Routing and the sidebar: five pages, then sample invoices, reset, the data disclosure and About."""

from __future__ import annotations

import streamlit as st

from app import nav, samples, state, ui
from app.views import assistant, dashboard, process, records, reports

PAGES = [
    (dashboard.render, "Dashboard", ":material/space_dashboard:", "dashboard"),
    (process.render, "Process Invoices", ":material/upload_file:", "process"),
    (records.render, "Invoice Records", ":material/receipt_long:", "records"),
    (reports.render, "Accounting & Reports", ":material/account_balance:", "reports"),
    (assistant.render, "AI Assistant", ":material/smart_toy:", "assistant"),
]

GUIDE = """**Two-minute demo**
1. **Dashboard → Try Sample Invoices**: a valid invoice is read and validated.
2. Check the extracted fields, the expense category and the validation.
3. **Approve & Post**: the journal entry appears; **View Accounting Records** shows the books updated.
4. **Try a problem invoice**: the price differs from the purchase order; the page shows the difference and the
   recommended action, and posting stays blocked.

**How it works.** AI reads each invoice; every value is checked against the document. Fixed rules, never the AI,
decide the checks, the coding, the approver and the journal entry. Approvals are simulated sign-offs by the role
with the authority; the workflow enforces approval limits and segregation of duties."""


def _sidebar() -> None:
    env = state.environment()
    with st.sidebar:
        st.divider()
        with st.popover("Sample invoices", icon=":material/description:", width="stretch"):
            st.caption("Eight invoices (PDF, Word, Excel) that exercise the checks: valid, duplicate, price above "
                       "the PO, unknown vendor, wrong tax, missing PO, bank-detail change.")
            samples.download_button("sidebar_download")
            if st.button("Open in Process Invoices", key="sidebar_samples", icon=":material/upload_file:",
                         width="stretch"):
                nav.go("process")
        with st.popover("Reset demo", icon=":material/restart_alt:", width="stretch"):
            st.write("Discard everything done in this session and start again?")
            if st.button("Reset now", type="primary", key="confirm_reset"):
                state.reset_session()
                st.toast("The demo was reset.", icon=":material/restart_alt:")
                st.rerun()
        with st.popover("About / Source code", icon=":material/info:", width="stretch"):
            st.markdown(GUIDE)
            if env.loaded.settings.app.source_url:
                st.markdown(f":material/code: [Source code]({env.loaded.settings.app.source_url}) · "
                            "documentation, test results and evaluation are in the repository.")
        rt = state.ai_runtime()
        st.caption(":material/bolt: Live AI on" if rt.live else f":material/cloud_off: Offline AI mode ({rt.reason})")
        st.caption(f"{state.company().get('name', 'The company')} is fictional. {ui.SYNTHETIC_NOTICE} Private session, deleted after "
                   f"{env.loaded.settings.public.workspace_ttl_minutes} minutes without activity.")


def run() -> None:
    st.set_page_config(page_title=ui.PRODUCT, page_icon=":material/receipt_long:", layout="wide")
    ui.setup_page()
    state.session()
    pages = []
    for fn, title, icon, path in PAGES:
        page = st.Page(ui.guarded(fn), title=title, icon=icon, url_path=path, default=(path == "dashboard"))
        nav.PAGES[path] = page
        pages.append(page)
    current = st.navigation(pages)
    _sidebar()
    current.run()
