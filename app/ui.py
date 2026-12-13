"""The design system and shared page parts: page header, status labels, KPI cards, tables and safe Markdown.

Money is shown only through ``apfi.ui_support.format`` and never changes a stored value; Markdown text with
amounts goes through ``md`` (which escapes ``$``). Every status has a label and an icon, never colour alone.
"""

from __future__ import annotations

import html
import logging
import uuid
from collections.abc import Callable

import pandas as pd
import streamlit as st

from apfi.ui_support import format as fmt
from apfi.ui_support.queries import ROLE_LABELS

log = logging.getLogger("apfi.app")

PRODUCT = "AI Accounts Payable"
SYNTHETIC_NOTICE = ("Synthetic data for a fictional company. Approvals and payments are simulated; nothing reaches "
                    "a bank or an ERP. Upload only synthetic or non-confidential documents.")

CSS = """
<style>
.block-container {max-width: 1480px; padding-top: 2.2rem; padding-bottom: 2rem; padding-left: 2rem; padding-right: 2rem;}
h1 {padding-top: 0 !important; padding-bottom: 0.1rem !important;}
[data-testid="stMetricLabel"] p {white-space: normal;}
.ap-subtitle {color: #475569; font-size: 0.98rem; margin: -0.35rem 0 0.7rem 0;}
.ap-kpis {display: grid; grid-template-columns: repeat(var(--cols, 4), minmax(0, 1fr)); gap: 12px; margin: 0.2rem 0 0.9rem 0;}
.ap-kpi {background: #FFFFFF; border: 1px solid #E2E8F0; border-radius: 10px; padding: 12px 16px;}
.ap-kpi-label {font-size: 0.84rem; font-weight: 600; color: #334155;}
.ap-kpi-value {font-size: 1.75rem; font-weight: 700; color: #0F172A; margin-top: 0.2rem;
               font-variant-numeric: tabular-nums; letter-spacing: -0.01em;}
.ap-kpi-note {font-size: 0.78rem; color: #64748B; margin-top: 0.15rem;}
.ap-kpi.warn {border-left: 4px solid #B45309;} .ap-kpi.bad {border-left: 4px solid #B91C1C;}
.ap-kpi.good {border-left: 4px solid #15803D;} .ap-kpi.info {border-left: 4px solid #0F766E;}
@media (max-width: 900px) {.ap-kpis {grid-template-columns: repeat(2, minmax(0, 1fr));}}
@media (max-width: 560px) {.ap-kpis {grid-template-columns: minmax(0, 1fr);} .ap-kpi-value {font-size: 1.45rem;}
  .block-container {padding-left: 1rem; padding-right: 1rem; padding-top: 1.2rem;}}
.ap-steps {display: flex; flex-wrap: wrap; gap: 6px; margin: 0.1rem 0 0.5rem 0;}
.ap-step {font-size: 0.78rem; padding: 3px 10px; border-radius: 999px; background: #E2E8F0; color: #334155;}
.ap-step.done {background: #DCFCE7; color: #166534;} .ap-step.now {background: #0F766E; color: #FFFFFF;}
.ap-step.stop {background: #FEE2E2; color: #991B1B;}
.ap-fields {display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 2px 18px; margin: 0.2rem 0 0.6rem 0;}
.ap-field {padding: 6px 0; border-bottom: 1px solid #EEF2F6;}
.ap-field-label {font-size: 0.75rem; color: #64748B; text-transform: uppercase; letter-spacing: 0.03em;}
.ap-field-value {font-size: 0.97rem; color: #0F172A; font-weight: 500; overflow-wrap: anywhere;}
.ap-field-value.missing {color: #B91C1C;}
.ap-field-value.money {font-variant-numeric: tabular-nums;}
@media (max-width: 560px) {.ap-fields {grid-template-columns: minmax(0, 1fr);}}
.ap-passed {display: flex; flex-wrap: wrap; gap: 6px; margin: 0.2rem 0 0.4rem 0;}
.ap-pass {font-size: 0.82rem; padding: 3px 10px; border-radius: 999px; background: #DCFCE7; color: #166534;}
.ap-brand .ap-name {font-size: 1.15rem; font-weight: 700; color: #FFFFFF; line-height: 1.2;}
.ap-brand .ap-sub {font-size: 0.8rem; color: #99F6E4; font-weight: 600; letter-spacing: 0.03em;}
</style>
"""

# status → (label, icon, badge colour)
STATUS = {
    "received": ("Received", ":material/inbox:", "gray"),
    "extracted": ("Extracted", ":material/document_scanner:", "blue"),
    "extraction_failed": ("Not readable", ":material/block:", "red"),
    "exception": ("Needs attention", ":material/error:", "red"),
    "pending_approval": ("Awaiting approval", ":material/pending_actions:", "orange"),
    "approved": ("Approved, ready to post", ":material/task_alt:", "blue"),
    "posted": ("Posted", ":material/account_balance:", "green"),
    "paid": ("Paid", ":material/payments:", "green"),
    "applied": ("Credit applied", ":material/payments:", "green"),
    "rejected": ("Rejected", ":material/cancel:", "gray"),
    "duplicate": ("Rejected as duplicate", ":material/content_copy:", "gray"),
    "reversed": ("Reversed", ":material/undo:", "gray"),
}
STEPS = ("Uploaded", "Extracted", "Classified", "Validated", "Approved", "Posted", "Paid")


def md(text: str) -> str:
    """Text for Markdown with $ escaped (Streamlit reads $...$ as LaTeX) and link, image and autolink syntax
    neutralized: invoice text, file names and model answers reach these strings, and none of them may make the
    browser load or offer an external address. The application's own strings never use Markdown links."""
    return (text or "").replace("$", "\\$").replace("[", "\\[").replace("]", "\\]").replace("<", "\\<")


def setup_page() -> None:
    st.html(CSS)


def header(title: str, subtitle: str | None = None) -> None:
    st.title(title)
    if subtitle:
        st.html(f'<div class="ap-subtitle">{html.escape(subtitle)}</div>')


def status_badge(status: str | None) -> None:
    label, icon, color = STATUS.get(status or "", ((status or "unknown").replace("_", " ").capitalize(),
                                                   ":material/help:", "gray"))
    st.badge(label, icon=icon, color=color)


def status_text(status: str | None) -> str:
    label, _, _ = STATUS.get(status or "", ((status or "—").replace("_", " ").capitalize(), "", ""))
    return label


def role_label(role: str | None) -> str:
    return ROLE_LABELS.get(role or "", (role or "—").replace("_", " ").title())


def kpis(cards: list[tuple[str, str, str, str]], cols: int = 4) -> None:
    """Cards of (label, value, note, tone) where tone is good | warn | bad | info | ''."""
    body = "".join(
        f'<div class="ap-kpi {html.escape(tone)}"><div class="ap-kpi-label">{html.escape(label)}</div>'
        f'<div class="ap-kpi-value">{html.escape(value)}</div><div class="ap-kpi-note">{html.escape(note)}</div></div>'
        for label, value, note, tone in cards)
    st.html(f'<div class="ap-kpis" style="--cols:{int(cols)}">{body}</div>')


def fields(items: list[tuple[str, str | None, str]]) -> None:
    """A two-column grid of (label, value, kind) where kind is '' | 'money'; a missing value is marked."""
    cells = []
    for label, value, kind in items:
        cls = "missing" if not value else kind
        cells.append(f'<div class="ap-field"><div class="ap-field-label">{html.escape(label)}</div>'
                     f'<div class="ap-field-value {cls}">{html.escape(value or "Not found")}</div></div>')
    st.html('<div class="ap-fields">' + "".join(cells) + "</div>")


def passed(titles: list[str]) -> None:
    """Checks that passed, as small green labels (each with a check mark, never colour alone)."""
    if titles:
        st.html('<div class="ap-passed">' + "".join(f'<span class="ap-pass">&#10003; {html.escape(t)}</span>'
                                                    for t in titles) + "</div>")


def stepper(status: str | None, *, payment_hold: bool = False) -> None:
    """Where an invoice is: Uploaded → Paid, with the step it stopped at marked."""
    reached = {"received": 1, "extracted": 2, "extraction_failed": 1, "exception": 3, "pending_approval": 4,
               "approved": 5, "posted": 6, "paid": 7, "applied": 7, "rejected": 4, "duplicate": 4,
               "reversed": 6}.get(status or "", 0)
    stop = status in ("exception", "extraction_failed", "rejected", "duplicate") or (status == "posted" and payment_hold)
    parts = []
    for i, name in enumerate(STEPS, start=1):
        cls = "done" if i <= reached else ""
        if i == reached + 1:
            cls = "stop" if stop else "now"
        parts.append(f'<span class="ap-step {cls}">{html.escape(name)}</span>')
    st.html('<div class="ap-steps">' + "".join(parts) + "</div>")


def table(rows: list[dict], *, key: str | None = None, select: bool = False, height: int | str = "auto",
          widths: dict[str, int | str] | None = None):
    """A plain table; with ``select`` a single row can be selected (returns the selected index or None)."""
    frame = pd.DataFrame(rows)
    config = {name: st.column_config.Column(width=w) for name, w in (widths or {}).items()}
    if not select:
        st.dataframe(frame, hide_index=True, width="stretch", height=height, column_config=config)
        return None
    event = st.dataframe(frame, hide_index=True, width="stretch", height=height, on_select="rerun",
                         selection_mode="single-row", key=key, column_config=config)
    picked = event.selection.rows if event and event.selection else []
    return picked[0] if picked else None


def csv_button(rows: list[dict], name: str, *, key: str) -> None:
    st.download_button("Download CSV", pd.DataFrame(rows).to_csv(index=False).encode("utf-8"), file_name=name,
                       mime="text/csv", icon=":material/download:", key=key)


def empty(message: str, icon: str = ":material/inbox:") -> None:
    st.info(message, icon=icon)


def guarded(render: Callable[[], None]) -> Callable[[], None]:
    """A page that fails shows a short message with a reference code; the details go to the server log only."""
    def page() -> None:
        try:
            render()
        except Exception:  # noqa: BLE001 - every page error is caught here
            reference = uuid.uuid4().hex[:8].upper()
            log.exception("page error %s", reference)
            st.error(f"Something went wrong on this page. Reference {reference}. Your session's data is unchanged; "
                     "try again, or reset the demo from the sidebar.", icon=":material/error:")
    page.__name__ = getattr(render, "__name__", "page")
    return page


def action_error(exc: Exception) -> None:
    """A refusal from the workflow (safe to show: it names the rule, never internals)."""
    st.error(md(str(exc)), icon=":material/block:")

