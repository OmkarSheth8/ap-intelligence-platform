"""Dashboard: what is owed, what needs attention, recent invoices and where the money goes."""

from __future__ import annotations

from decimal import Decimal

import altair as alt
import pandas as pd
import streamlit as st

from app import nav, plain, samples, state, ui
from apfi.ui_support import format as fmt
from apfi.ui_support import queries


def _spend(conn, env, s) -> list[dict]:
    accounts = s.policy.accounting.accounts
    rows = queries.spend_by_account(conn, start=env.fiscal_year_start, end=env.as_of, ap_account=accounts.ap)
    totals: dict[str, Decimal] = {}
    for r in rows:
        name = plain.category(r["account"], r["name"], grni=accounts.grni)
        totals[name] = totals.get(name, Decimal("0")) + r["amount"]
    ranked = sorted(totals.items(), key=lambda kv: -kv[1])
    top, rest = ranked[:7], ranked[7:]
    if rest:
        top.append(("All other categories", sum((v for _, v in rest), Decimal("0"))))
    return [{"Category": k, "Amount": float(v), "Label": fmt.usd(v)} for k, v in top]


def render() -> None:
    env, s = state.environment(), state.session()
    ui.header(ui.PRODUCT, "Automatically process invoices, detect financial discrepancies and maintain accurate "
                          "accounting records.")
    c1, c2, _ = st.columns([1, 1, 3])
    if c1.button("Upload Invoices", type="primary", icon=":material/upload_file:", width="stretch", key="dash_upload"):
        nav.go("process")
    if c2.button("Try Sample Invoices", icon=":material/play_circle:", width="stretch", key="dash_try"):
        st.session_state["pending_samples"] = [samples.by_number(samples.VALID)]
        st.session_state.pop("process_doc", None)
        nav.go("process")
    with s.reader() as conn:
        figures = queries.dashboard(conn, env.as_of)
        records = queries.invoice_records(conn)
        spend = _spend(conn, env, s)
    aging = s.ap_aging()
    session_docs = [r for r in records if r["origin"] != "history"]
    awaiting = sum(r["status"] in ("pending_approval", "approved") for r in records)
    flagged = sum(r["status"] in ("exception", "extraction_failed") for r in records)
    ui.kpis([
        ("Invoices Processed", fmt.count(len(records)), f"fiscal year to date · {len(session_docs)} in this session",
         "info"),
        ("Awaiting Review", fmt.count(awaiting), "approval or posting", "warn" if awaiting else "good"),
        ("Flagged Invoices", fmt.count(flagged),
         f"held from posting · {fmt.plural(figures['payment_holds'], 'payment hold')}", "bad" if flagged else "good"),
        ("Outstanding Accounts Payable", fmt.usd(figures["open_ap"]),
         f"{fmt.plural(figures['open_items'], 'unpaid invoice')} · {fmt.usd(figures['due_7_days'])} due in 7 days", ""),
    ])
    left, right = st.columns([2, 1], gap="large")
    grni = s.policy.accounting.accounts.grni
    with left:
        st.markdown("**Recent invoices**")
        recent = records[:10]
        picked = ui.table([{"Invoice": r["invoice_number"] or r["doc_id"], "Vendor": r["vendor"] or "Unidentified",
                            "Amount": fmt.usd(r["total"]),
                            "Category": plain.category(r["account"], r["account_name"], grni=grni),
                            "Status": ui.status_text(r["status"]), "Action": "View"} for r in recent],
                          key="dash_recent", select=True,
                          widths={"Invoice": 88, "Vendor": 165, "Amount": 82, "Category": 130, "Status": 125,
                                  "Action": 50})
        st.caption("Select a row to open the invoice.")
        if picked is not None:
            nav.go("records", doc_id=recent[picked]["doc_id"])
    with right:
        st.markdown("**Expenses by category** · fiscal year to date")
        if spend:
            base = alt.Chart(pd.DataFrame(spend)).encode(
                y=alt.Y("Category:N", sort=None, title=None, axis=alt.Axis(labelLimit=150)),
                x=alt.X("Amount:Q", title=None, axis=None, scale=alt.Scale(type="sqrt")),
                tooltip=["Category", alt.Tooltip("Label:N", title="Amount")])
            st.altair_chart((base.mark_bar(cornerRadius=3, color="#0F766E")
                             + base.mark_text(align="left", dx=4, color="#334155", fontSize=11).encode(text="Label:N"))
                            .properties(height=240), width="stretch")
            st.caption("Posted vendor invoices by account. Bar length on a square-root scale, so small categories "
                       "stay visible; the figures are exact.")
        st.markdown(f"**Outstanding payables by age** · as of {fmt.day(env.as_of)}")
        frame = pd.DataFrame([{"Age": "Not yet due" if k == "current" else k.replace("over ", "> "),
                               "Amount": float(v), "Label": fmt.usd(v)} for k, v in aging.buckets.items()])
        st.altair_chart(alt.Chart(frame).mark_bar(cornerRadius=3, color="#102840").encode(
            x=alt.X("Age:N", sort=None, title="Days past due", axis=alt.Axis(labelAngle=0, labelOverlap=False)),
            y=alt.Y("Amount:Q", title="USD", axis=alt.Axis(format="$,.2s")),
            tooltip=["Age", alt.Tooltip("Label:N", title="Amount")]).properties(height=180), width="stretch")
