"""Routing and the sidebar: brand, persona (simulated user), AI status and the session reset."""

from __future__ import annotations

import streamlit as st

from apfi.workflow.lifecycle import APPROVE_PERMISSIONS

from app import nav, state, ui
from app.views import (
    about, accounting, approvals, assistant, audit, dashboard, evaluation, exceptions, processing, statements,
    vendors,
)

PAGES = {
    "Overview": [(dashboard.render, "Dashboard", ":material/space_dashboard:", "dashboard")],
    "Accounts payable": [
        (processing.render, "Invoice Processing", ":material/upload_file:", "processing"),
        (exceptions.render, "Exception Management", ":material/assignment_late:", "exceptions"),
        (approvals.render, "Approval Center", ":material/approval:", "approvals"),
        (vendors.render, "Vendor Management", ":material/storefront:", "vendors"),
    ],
    "Accounting & reporting": [
        (accounting.render, "Accounting", ":material/account_balance:", "accounting"),
        (statements.render, "Financial Statements", ":material/finance:", "statements"),
    ],
    "Intelligence & governance": [
        (assistant.render, "AI Financial Assistant", ":material/smart_toy:", "assistant"),
        (audit.render, "Audit & Controls", ":material/policy:", "audit"),
        (evaluation.render, "Evaluation & Performance", ":material/monitoring:", "evaluation"),
    ],
    "About": [(about.render, "About & Demo Guide", ":material/menu_book:", "about")],
}


def _sidebar() -> None:
    env = state.environment()
    with st.sidebar:
        name = ui.html.escape(state.company().get("name", ""))
        st.html(f'<div class="ap-brand"><div class="ap-name">{ui.PRODUCT}</div>'
                f'<div class="ap-sub">{name} · fictional demo company</div></div>')
        people = state.personas()
        labels = {p["role"]: f"{ui.role_label(p['role'])} · {p['name']}" for p in people}
        st.selectbox("Acting as (simulated user)", list(labels), format_func=labels.get, key="persona_role",
                     help="Each persona has the permissions of its role. Switch personas to walk the workflow; "
                          "segregation of duties and approval limits are enforced for each one.")
        p = state.persona()
        approves = APPROVE_PERMISSIONS.get(p["role"]) in p["permissions"]   # the authority the workflow enforces
        limit = ("no approval authority" if not approves else "no approval limit" if p["limit"] is None
                 else f"approval limit {ui.fmt.usd(p['limit'])}")
        st.caption(ui.md(f"{p['title']} · {limit}"))
        st.divider()
        rt = state.ai_runtime()
        usage = state.usage()
        if rt.live:
            st.caption(f":material/bolt: Live AI on · {usage.remaining('assistant_questions')} questions, "
                       f"{usage.remaining('live_extractions')} live extractions left in this session")
        else:
            st.caption(f":material/cloud_off: Offline mode ({rt.reason}). Samples replay recorded extractions; "
                       "the assistant answers from records without AI.")
        with st.popover("Reset demo", icon=":material/restart_alt:", width="stretch"):
            st.write("Discard everything done in this session and start again from the seeded company?")
            if st.button("Reset now", type="primary", key="confirm_reset"):
                state.reset_session()
                st.toast("The demo was reset.", icon=":material/restart_alt:")
                st.rerun()
        st.caption("Private session: your documents and decisions are visible only to you and are deleted after "
                   f"{env.loaded.settings.public.workspace_ttl_minutes} minutes without activity.")
        if env.loaded.settings.app.source_url:
            st.caption(f":material/code: [Source code]({env.loaded.settings.app.source_url})")


def run() -> None:
    st.set_page_config(page_title=ui.PRODUCT, page_icon=":material/receipt_long:", layout="wide")
    ui.setup_page()
    state.session()
    pages = {}
    for section, items in PAGES.items():
        pages[section] = []
        for fn, title, icon, path in items:
            page = st.Page(ui.guarded(fn), title=title, icon=icon, url_path=path, default=(path == "dashboard"))
            nav.PAGES[path] = page
            pages[section].append(page)
    current = st.navigation(pages)
    _sidebar()
    current.run()
