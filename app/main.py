"""Routing: the application name and exactly three pages in the sidebar, and the floating AP Assistant."""

from __future__ import annotations

import streamlit as st

from app import chat, nav, state, ui
from app.views import dashboard, records, reports

PAGES = [
    (dashboard.render, "Dashboard", ":material/space_dashboard:", "dashboard"),
    (records.render, "Invoice Records", ":material/receipt_long:", "records"),
    (reports.render, "Accounting & Reports", ":material/account_balance:", "reports"),
]


def run() -> None:
    st.set_page_config(page_title=ui.APP_NAME, page_icon=":material/receipt_long:", layout="wide")
    ui.setup_page()
    state.session()
    st.logo(ui.brand_svg(), size="large")
    pages = []
    for fn, title, icon, path in PAGES:
        page = st.Page(ui.guarded(fn), title=title, icon=icon, url_path=path, default=(path == "dashboard"))
        nav.PAGES[path] = page
        pages.append(page)
    current = st.navigation(pages)
    chat.render()               # drawn before the page, so a page that stops early still has it
    current.run()
