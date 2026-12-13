"""Invoice Records: every invoice in the books, searchable, with its details and the actions it permits."""

from __future__ import annotations

import streamlit as st

from app import invoice, plain, state, ui
from apfi.ui_support import format as fmt
from apfi.ui_support import queries


def render() -> None:
    ui.header("Invoice Records", "Find any invoice, see why it is where it is, and take the next step.")
    s = state.session()
    with s.reader() as conn:
        records = queries.invoice_records(conn)
    grni = s.policy.accounting.accounts.grni
    for r in records:
        r["category"] = plain.category(r["account"], r["account_name"], grni=grni)
    view = st.segmented_control("Show", list(plain.FILTERS), default="All invoices", key="rec_filter",
                                label_visibility="collapsed") or "All invoices"
    c1, c2, c3 = st.columns([2, 1, 1])
    search = c1.text_input("Search", placeholder="Search invoice number, vendor or amount", key="rec_search",
                           label_visibility="collapsed", icon=":material/search:")
    vendors = sorted({r["vendor"] for r in records if r["vendor"]})
    vendor = c2.selectbox("Vendor", ["All vendors", *vendors], key="rec_vendor", label_visibility="collapsed")
    categories = sorted({r["category"] for r in records})
    category = c3.selectbox("Category", ["All categories", *categories], key="rec_category",
                            label_visibility="collapsed")
    statuses = plain.FILTERS[view]
    needle = (search or "").strip().lower()
    shown = [r for r in records
             if (statuses is None or r["status"] in statuses)
             and (vendor == "All vendors" or r["vendor"] == vendor)
             and (category == "All categories" or r["category"] == category)
             and (not needle or needle in " ".join(str(x) for x in (r["invoice_number"], r["vendor"], r["doc_id"],
                                                                     fmt.usd(r["total"]), r["total"])).lower())]
    total = sum((r["total"] or 0 for r in shown), 0)
    st.caption(ui.md(f"{fmt.plural(len(shown), 'invoice')} · {fmt.usd(total)}"))
    if not shown:
        ui.empty("No invoice matches. Clear the search or choose another filter.")
        return
    picked = ui.table([{"Invoice": r["invoice_number"] or r["doc_id"], "Vendor": r["vendor"] or "Unidentified",
                        "Invoice date": fmt.day(r["invoice_date"]) if r["invoice_date"] else "",
                        "Amount": fmt.usd(r["total"]), "Expense category": r["category"],
                        "Due date": fmt.day(r["due_date"]) if r["due_date"] else "",
                        "Status": ui.status_text(r["status"]) + (" · payment on hold" if r["payment_hold"] else ""),
                        "Action": plain.next_action(r["status"], payment_hold=r["payment_hold"])}
                       for r in shown], key=f"rec_table_{view}", select=True,
                      height=min(320, 40 + 35 * len(shown)))
    ids = [r["doc_id"] for r in shown]
    if picked is not None:
        st.session_state["selected_doc"] = ids[picked]
    selected = st.session_state.get("selected_doc")
    if selected not in {r["doc_id"] for r in records}:
        st.caption("Select an invoice to see its details, the original document, any discrepancies, its approval "
                   "history and its accounting entry.")
        return
    st.divider()
    invoice.show(selected, key="records")
