"""Dashboard: a financial overview of this session, computed from its own ledger.

Every figure comes from the same session ledger and report functions as Invoice Records and Accounting & Reports:
documents registered in this session, and posted journal lines only. A new session therefore shows zeros, a
processed but unposted invoice changes no balance, and an unpaid invoice moves no cash. Nothing here is fixed or
illustrative.
"""

from __future__ import annotations

import html
from decimal import Decimal

import streamlit as st

from app import nav, state, ui
from apfi.ui_support import format as fmt
from apfi.ui_support import queries

ZERO = Decimal("0")
POSTED = ("posted", "paid")
RECENT = 5                                    # journal entries shown, newest first
NO_TRANSACTIONS = "No transactions yet"
EMPTY_JOURNAL = "No journal entries yet. Entries appear here when invoices are approved and posted."
EMPTY_RECONCILIATION = "No transactions yet: both balances are $0.00."
AGING_LABELS = {"current": "Current", "1-30": "1–30 days overdue", "31-60": "31–60 days overdue",
                "61-90": "61–90 days overdue", "over 90": "Over 90 days overdue"}


def _e(text: object) -> str:
    return html.escape(str(text))


def _panel(title: str, body: str, *, note: str = "") -> str:
    tail = f'<div class="ap-panel-note">{_e(note)}</div>' if note else ""
    return f'<div class="ap-panel"><div class="ap-panel-title">{_e(title)}</div>{body}{tail}</div>'


def _lines(rows: list[tuple[str, str]], *, total: tuple[str, str] | None = None) -> str:
    """Label and amount rows, with an optional total row below a rule."""
    body = "".join(f'<tr><td>{_e(label)}</td><td class="num">{_e(value)}</td></tr>' for label, value in rows)
    if total:
        body += f'<tr class="ap-total"><td>{_e(total[0])}</td><td class="num">{_e(total[1])}</td></tr>'
    return f'<table class="ap-mini">{body}</table>'


# ------------------------------------------------------------------------------------------- figures


def figures() -> dict:
    """Everything the page shows, read from this session's ledger (also used by the tests)."""
    s = state.session()
    with s.reader() as conn:
        docs = queries.session_documents(conn)
        entries = queries.journal_entries(conn, status="posted", session_only=True, limit=RECENT)
        lines = {e["je_id"]: queries.journal_lines(conn, e["je_id"]) for e in entries}
    recs = {r.name: r for r in s.reconciliations()}
    tb = s.trial_balance()
    if not entries:
        tb_status = NO_TRANSACTIONS
    else:
        tb_status = "Balanced" if tb.balanced else "Out of balance"
    return {
        "documents": docs, "entries": entries, "lines": lines,
        "invoices_processed": len(docs),
        "posted_total": sum((d["total"] or ZERO for d in docs if d["status"] in POSTED), ZERO),
        "ap": recs["Accounts payable"], "tb": tb, "tb_status": tb_status,
        "bs": s.balance_sheet(), "inc": s.income_statement(), "aging": s.ap_aging(),
    }


# ------------------------------------------------------------------------------------------- sections


def _kpis(f: dict) -> None:
    ap = f["ap"]
    posted = sum(d["status"] in POSTED for d in f["documents"])
    tone = {"Balanced": "good text", "Out of balance": "bad text"}.get(f["tb_status"], "text")
    ui.kpis([
        ("Accounts Payable", fmt.usd(ap.ledger), "posted invoices not yet paid", "info"),
        ("Trial Balance Status", f["tb_status"],
         "debits equal credits" if f["tb_status"] == "Balanced" else
         "debits and credits differ" if f["tb_status"] == "Out of balance" else "nothing posted in this session",
         tone),
        ("Invoices Processed", str(f["invoices_processed"]), "in this session", ""),
        ("Total Posted Amount", fmt.usd(f["posted_total"]), f"{fmt.plural(posted, 'invoice')} posted", ""),
    ])


def _journal(f: dict) -> str:
    if not f["entries"]:
        return _panel("Recent Journal Entries", f'<div class="ap-panel-empty">{_e(EMPTY_JOURNAL)}</div>')
    numbers = {d["doc_id"]: d["invoice_number"] for d in f["documents"]}
    head = "".join(f'<th class="{"num" if h in ("Debit", "Credit") else ""}">{h}</th>'
                   for h in ("Entry", "Date", "Invoice", "Account", "Debit", "Credit"))
    rows = []
    for e in f["entries"]:
        ref = numbers.get(e["doc_id"]) or ("Payment " + e["reference"] if e["source"] == "ap_payment"
                                          else e["reference"]) or "—"
        for n, ln in enumerate(f["lines"][e["je_id"]]):
            first = n == 0
            rows.append(f'<tr class="{"ap-first" if first else ""}"><td>{_e(e["je_id"]) if first else ""}</td>'
                        f'<td>{_e(fmt.day(e["entry_date"])) if first else ""}</td>'
                        f'<td>{_e(ref) if first else ""}</td>'
                        f'<td>{_e(ln["account"] + " " + ln["account_name"])}</td>'
                        f'<td class="num">{_e(fmt.usd(ln["debit"])) if ln["debit"] else ""}</td>'
                        f'<td class="num">{_e(fmt.usd(ln["credit"])) if ln["credit"] else ""}</td></tr>')
    table = f'<div class="ap-scroll"><table class="ap-grid"><tr>{head}</tr>{"".join(rows)}</table></div>'
    return _panel("Recent Journal Entries", table,
                  note=f"The {fmt.plural(len(f['entries']), 'latest posted entry', 'latest posted entries')}; "
                       "all entries are in Accounting & Reports.")


def _reconciliation(f: dict) -> str:
    ap = f["ap"]
    rows = [("Accounts payable subledger", fmt.usd(ap.subledger)),
            ("General ledger accounts payable (2000)", fmt.usd(ap.ledger))]
    if not f["entries"]:
        status, cls = NO_TRANSACTIONS, "neutral"
    elif ap.reconciled:
        status, cls = "✓ Reconciled", "good"
    else:
        status, cls = f"✗ Not reconciled: difference {fmt.usd(ap.difference)}", "bad"
    body = _lines(rows, total=("Difference", fmt.usd(ap.difference)))
    body += f'<div class="ap-recon {cls}">{_e(status)}</div>'
    note = EMPTY_RECONCILIATION if not f["entries"] else "Open invoices, less unapplied credit notes, against the " \
                                                         "control account."
    return _panel("Subledger Reconciliation", body, note=note)


def _balance_sheet(f: dict) -> str:
    bs = f["bs"]
    rows = [("Assets", fmt.usd(bs.assets.total)), ("Liabilities", fmt.usd(bs.liabilities.total)),
            ("Equity", fmt.usd(bs.total_equity))]
    return _panel("Balance Sheet", _lines(rows, total=("Total Liabilities & Equity",
                                                       fmt.usd(bs.liabilities.total + bs.total_equity))),
                  note=f"As of {fmt.day(bs.as_of)}. No opening balances.")


def _income_statement(f: dict) -> str:
    inc = f["inc"]
    rows = [("Revenue", fmt.usd(inc.revenue.total)), ("Cost of Goods Sold", fmt.usd(inc.cost_of_sales.total)),
            ("Operating Expenses", fmt.usd(inc.operating_expenses.total))]
    if inc.other.total:
        rows.append(("Other income and expense", fmt.usd(inc.other.total)))
    label = "Net Income" if inc.net_income >= 0 else "Net Loss"
    return _panel("Income Statement", _lines(rows, total=(label, fmt.usd(inc.net_income))),
                  note="Vendor invoices only: no revenue is recorded.")


def _aging(f: dict) -> str:
    aging = f["aging"]
    top = max(aging.buckets.values(), default=ZERO)
    bars = []
    for bucket, amount in aging.buckets.items():
        width = int(amount / top * 100) if top > 0 and amount > 0 else 0
        bars.append(f'<div class="ap-bar-row"><div class="ap-bar-head"><span>{_e(AGING_LABELS.get(bucket, bucket))}'
                    f'</span><span class="num">{_e(fmt.usd(amount))}</span></div>'
                    f'<div class="ap-bar-track"><div class="ap-bar-fill" style="width:{width}%"></div></div></div>')
    body = "".join(bars) + _lines([], total=("Total outstanding", fmt.usd(aging.total)))
    return _panel("Accounts Payable Aging", body, note=f"Posted, unpaid invoices by days past due, as of "
                                                       f"{fmt.day(aging.as_of)}.")


# ------------------------------------------------------------------------------------------- page


def render() -> None:
    left, right = st.columns([4, 1], vertical_alignment="center")
    with left:
        ui.header("Dashboard", "Financial overview · Current session")
    with right:
        if st.button("Upload Invoices", icon=":material/upload_file:", type="primary", key="dash_upload",
                     width="stretch"):
            nav.go("upload")
    f = figures()
    _kpis(f)
    journal, recon = st.columns([2, 1], gap="medium")
    with journal:
        st.html(_journal(f))
    with recon:
        st.html(_reconciliation(f))
    bs, inc, aging = st.columns(3, gap="medium")
    with bs:
        st.html(_balance_sheet(f))
    with inc:
        st.html(_income_statement(f))
    with aging:
        st.html(_aging(f))
    st.caption(":material/info: Session-generated summaries of the invoices posted and payments recorded in this "
               "session, not complete financial statements. The detail is in Accounting & Reports.")
