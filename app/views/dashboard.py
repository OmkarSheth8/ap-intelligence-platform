"""Dashboard: the AP position, this session's pipeline, what the selected persona can act on, reconciliations."""

from __future__ import annotations

import altair as alt
import pandas as pd
import streamlit as st

from app import nav, state, ui
from apfi.ui_support import format as fmt
from apfi.ui_support import queries


def render() -> None:
    env, s = state.environment(), state.session()
    ui.header("Dashboard", f"{state.company().get('name', '')} · accounts payable position and work queue")
    ui.notice(env.loaded.settings.app.demo_as_of)
    with s.reader() as conn:
        figures = queries.dashboard(conn, env.as_of)
        p = state.persona()
        queue = queries.work_queue(conn, p["role"], p["permissions"])
        docs = queries.session_documents(conn)
    aging = s.ap_aging()
    recs = s.reconciliations()

    ui.kpis([
        ("Open accounts payable", fmt.usd(figures["open_ap"]), f"{fmt.plural(figures['open_items'], 'posted invoice')} unpaid", "info"),
        ("Due within 7 days", fmt.usd(figures["due_7_days"]), fmt.plural(figures["due_7_count"], "invoice"), "warn" if figures["due_7_count"] else ""),
        ("Exceptions to resolve", fmt.count(figures["exceptions"]), f"{fmt.plural(figures['posting_holds'], 'posting hold')} active", "bad" if figures["exceptions"] else "good"),
        ("Awaiting approval", fmt.count(figures["pending_approval"]), f"{fmt.plural(figures['payment_holds'], 'payment hold')} active", "warn" if figures["pending_approval"] else ""),
    ])

    if not docs:
        ui.empty("No documents processed in this session yet. Open **Invoice Processing** and load the eight demo "
                 "invoices, or follow the walkthrough in **About & Demo Guide**.", icon=":material/rocket_launch:")
        c1, c2, _ = st.columns([1, 1, 2])
        if c1.button("Go to Invoice Processing", type="primary", icon=":material/upload_file:"):
            nav.go("processing")
        if c2.button("Open the guided demo", icon=":material/menu_book:", key="dash_guide"):
            nav.go("about")

    left, right = st.columns([3, 2], gap="large")
    with left:
        with st.container(border=True, key="card_queue"):
            st.subheader(f"Your work queue · {ui.role_label(p['role'])}")
            if not queue:
                st.caption("Nothing for this persona right now. Switch persona in the sidebar to see other work.")
            for item in queue[:10]:
                c1, c2, c3 = st.columns([2, 3, 2])
                c1.markdown(f"**{item['doc_id']}**")
                c2.write(ui.md(f"{item['action']}" + (f" · {item['detail']}" if item["detail"] else "")))
                if c3.button("Open", key=f"q_{item['doc_id']}_{item['page']}", icon=":material/arrow_forward:"):
                    nav.go(item["page"], doc_id=item["doc_id"])
        with st.container(border=True, key="card_pipeline"):
            st.subheader("This session's documents")
            if docs:
                frame = pd.DataFrame([{"status": ui.status_text(d["status"]), "documents": 1} for d in docs])
                counts = frame.groupby("status", as_index=False).sum()
                st.altair_chart(alt.Chart(counts).mark_bar(cornerRadius=4).encode(
                    x=alt.X("documents:Q", title="Documents", axis=alt.Axis(tickMinStep=1)),
                    y=alt.Y("status:N", title=None, sort="-x"),
                    tooltip=["status", "documents"]).properties(height=max(120, 32 * len(counts))),
                    width="stretch")
            else:
                st.caption("Nothing processed yet.")
    with right:
        with st.container(border=True, key="card_aging"):
            st.subheader("AP aging")
            frame = pd.DataFrame([{"bucket": k, "amount": float(v)} for k, v in aging.buckets.items()])
            st.altair_chart(alt.Chart(frame).mark_bar(cornerRadius=4).encode(
                x=alt.X("bucket:N", sort=list(aging.buckets), title=None),
                y=alt.Y("amount:Q", title="USD"),
                tooltip=[alt.Tooltip("bucket:N"), alt.Tooltip("amount:Q", format="$,.2f")]).properties(height=220),
                width="stretch")
            st.caption(ui.md(f"Total {fmt.usd(aging.total)} as of {fmt.day(env.as_of)} (posted, unpaid)."))
        with st.container(border=True, key="card_recs"):
            st.subheader("Reconciliations")
            for r in recs:
                icon = ":material/check_circle:" if r.reconciled else ":material/error:"
                st.markdown(ui.md(f"{icon} **{r.name}**: {fmt.usd(r.ledger)} vs {fmt.usd(r.subledger)} "
                                  f"{'· reconciled' if r.reconciled else '· DIFFERENCE'}"))
            st.caption("Recomputed from the ledger on every page load.")
