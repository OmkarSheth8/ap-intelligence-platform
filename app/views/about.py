"""About & Demo Guide: what the platform does, a guided walkthrough, and the data and AI disclosures."""

from __future__ import annotations

import streamlit as st

from app import nav, state, ui

WALKTHROUGH = (
    ("AP Clerk", "Invoice Processing", "processing",
     "Process the eight sample invoices (free: recorded AI extractions are replayed). Watch each document move "
     "through extraction, vendor identification, classification and the controls."),
    ("AP Clerk", "Exception Management", "exceptions",
     "Open sample 7 (missing PO number). Add the PO from the list of open POs, give a reason and revalidate: the "
     "three-way match now passes and it moves to approval. Reject sample 3 as a duplicate of the paid invoice."),
    ("AP Manager / Department Head / CFO", "Approval Center", "approvals",
     "Switch persona in the sidebar. Each invoice needs approvers from the matrix (amount and department); a person "
     "cannot approve their own correction. Sample 8 ($36,000 software) needs the CFO."),
    ("Controller or AP Manager", "Approval Center", "approvals",
     "Post the approved invoices. Each posting creates a balanced journal entry: GRNI for received inventory, "
     "Prepaid for the annual subscription, expense for legal services."),
    ("Treasury", "Vendor Management", "vendors",
     "Sample 8 carries a bank-detail change, so it is on payment hold although it posted. Verify the change "
     "(simulated call-back), which releases the payment hold."),
    ("Treasury", "Accounting", "accounting",
     "Run a simulated payment, then reverse one entry as Controller. Corrections are always new reversing entries."),
    ("Anyone", "Financial Statements", "statements",
     "The balance sheet, income statement and AP aging update with every posting; all four reconciliations hold "
     "(AP control = subledger, GRNI, trial balance, assets = liabilities + equity)."),
    ("Anyone", "AI Financial Assistant", "assistant",
     "Ask \"Why is DOC-S-0005 on hold?\" or \"Which invoices are on payment hold?\" Answers cite their sources. "
     "Ask it to approve or pay something: it refuses."),
)


def render() -> None:
    env = state.environment()
    company = state.company()
    ui.header("About & Demo Guide", "What this platform is, how to try it, and what it is not")
    ui.notice(env.loaded.settings.app.demo_as_of)
    st.markdown(ui.md(
        f"""**An AI-assisted accounts payable and financial intelligence platform**, demonstrated on
**{company.get('name', 'a fictional company')}**, a fictional manufacturer. It takes vendor invoices (PDF, Word or
Excel) from upload to the general ledger and the financial statements:

upload → AI extraction → normalization → vendor identification → classification → validation (19 controls) →
exceptions → approval → journal entry → posting → reporting.

**AI reads; deterministic code decides.** The model extracts the printed facts, and every value is checked against
the document's own text and arithmetic. Controls, coding, approvals and accounting are fixed rules over those
verified facts, in exact decimal arithmetic. The AI assistant explains and cites; it cannot approve, post, pay or
change anything."""))
    st.subheader("Guided demo (about 10 minutes)")
    for i, (who, page, key, text) in enumerate(WALKTHROUGH, 1):
        with st.container(border=True):
            c1, c2 = st.columns([5, 1])
            c1.markdown(ui.md(f"**{i}. {page}** · as {who}"))
            c1.caption(ui.md(text))
            if c2.button("Open", key=f"walk_{i}", icon=":material/arrow_forward:"):
                nav.go(key)
    st.caption("Use **Reset demo** in the sidebar at any time to start again from the seeded books.")
    c1, c2 = st.columns(2)
    with c1:
        st.subheader("Data")
        st.markdown(ui.md(
            """- **Everything is synthetic.** The company, people, vendors, purchase orders, history and invoices were
  generated for this demo. Any resemblance to real organizations is coincidental.
- **Your workspace is private.** Each visitor gets their own copy of the books in a temporary folder; nobody else
  sees your documents or actions, and the workspace is deleted after inactivity or on reset.
- **Upload only synthetic or non-confidential documents.** Approvals, postings and payments are simulated; nothing
  leaves this demo."""))
    with c2:
        st.subheader("AI")
        st.markdown(ui.md(
            """- The sample invoices replay **recorded** AI extractions, so they cost nothing and give the same result
  every time.
- An uploaded document, an assistant question or an explanation may be sent to **OpenAI** (Responses API, with
  storage disabled) when live AI is on. Per-session limits and a daily budget cap apply; when either is reached the
  app continues **offline**, with the same sources and rules.
- Instructions found inside documents are treated as data, never followed; such text is flagged for review."""))
    st.subheader("Limitations")
    st.markdown(ui.md(
        """- A demonstration, not an accounting system of record: single currency (USD), one legal entity, a simplified
  chart of accounts and tax table, and no bank or ERP connections.
- Approvals are recorded for simulated personas chosen in the sidebar; there is no real authentication.
- Scanned (image-only) documents are refused rather than read with OCR.
- Extraction accuracy figures on the Evaluation page apply to the documents they were measured on."""))
    if env.loaded.settings.app.source_url:
        st.markdown(f"**Source code:** [{env.loaded.settings.app.source_url}]({env.loaded.settings.app.source_url})")
