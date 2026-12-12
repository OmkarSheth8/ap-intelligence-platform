"""The design system and shared page parts: header and notices, status labels, KPI cards, tables, money.

Money is shown only through ``apfi.ui_support.format`` and never changes a stored value; Markdown text with
amounts goes through ``md`` (which escapes ``$``). Every status has a label and an icon, never colour alone.
"""

from __future__ import annotations

import html
import logging
import uuid
from collections.abc import Callable

import streamlit as st

from apfi.ui_support import format as fmt
from apfi.ui_support.queries import ROLE_LABELS

log = logging.getLogger("apfi.app")

PRODUCT = "AP Intelligence Platform"
SYNTHETIC_NOTICE = ("Demonstration with a fictional company and synthetic data. Upload only synthetic or "
                    "non-confidential documents. Approvals and payments are simulated: nothing reaches a bank or "
                    "an ERP.")

CSS = """
<style>
.block-container {max-width: 1500px; padding-left: 2rem; padding-right: 2rem;}
[class*="st-key-card"] {background-color: #FFFFFF;}
[data-testid="stMetricLabel"] p {white-space: normal;}
.ap-kpis {display: grid; grid-template-columns: repeat(var(--cols, 4), minmax(0, 1fr)); gap: 12px; margin: 0.2rem 0 0.8rem 0;}
.ap-kpi {background: #FFFFFF; border: 1px solid #E2E8F0; border-radius: 10px; padding: 14px 16px; min-height: 112px;}
.ap-kpi-label {font-size: 0.85rem; font-weight: 600; color: #334155;}
.ap-kpi-value {font-size: 1.85rem; font-weight: 700; color: #0F172A; margin-top: 0.3rem;
               font-variant-numeric: tabular-nums; letter-spacing: -0.01em; overflow-wrap: anywhere;}
.ap-kpi-note {font-size: 0.78rem; color: #64748B; margin-top: 0.25rem;}
.ap-kpi.warn {border-left: 4px solid #B45309;} .ap-kpi.bad {border-left: 4px solid #B91C1C;}
.ap-kpi.good {border-left: 4px solid #15803D;} .ap-kpi.info {border-left: 4px solid #0F766E;}
@media (max-width: 900px) {.ap-kpis {grid-template-columns: repeat(2, minmax(0, 1fr));}}
@media (max-width: 560px) {.ap-kpis {grid-template-columns: minmax(0, 1fr);} .ap-kpi {min-height: 0;}
  .ap-kpi-value {font-size: 1.5rem; overflow-wrap: normal; white-space: nowrap;}}
.ap-steps {display: flex; flex-wrap: wrap; gap: 6px; margin: 0.3rem 0 0.6rem 0;}
.ap-step {font-size: 0.78rem; padding: 3px 10px; border-radius: 999px; background: #E2E8F0; color: #334155;}
.ap-step.done {background: #DCFCE7; color: #166534;} .ap-step.now {background: #0F766E; color: #FFFFFF;}
.ap-step.stop {background: #FEE2E2; color: #991B1B;}
.ap-brand .ap-name {font-size: 1.2rem; font-weight: 700; color: #FFFFFF; line-height: 1.2;}
.ap-brand .ap-sub {font-size: 0.82rem; color: #99F6E4; font-weight: 600; letter-spacing: 0.03em;}
.ap-subtitle {color: #64748B; font-size: 0.95rem; margin-top: -0.6rem; margin-bottom: 0.4rem;}
</style>
"""

# status → (label, icon, badge colour)
STATUS = {
    "received": ("Received", ":material/inbox:", "gray"),
    "extracted": ("Extracted", ":material/document_scanner:", "blue"),
    "extraction_failed": ("Not readable", ":material/block:", "red"),
    "exception": ("Exception", ":material/error:", "orange"),
    "pending_approval": ("Pending approval", ":material/pending_actions:", "blue"),
    "approved": ("Approved", ":material/task_alt:", "violet"),
    "posted": ("Posted", ":material/account_balance:", "green"),
    "paid": ("Paid (simulated)", ":material/payments:", "green"),
    "applied": ("Credit applied", ":material/payments:", "green"),
    "rejected": ("Rejected", ":material/cancel:", "gray"),
    "duplicate": ("Duplicate", ":material/content_copy:", "gray"),
    "reversed": ("Reversed", ":material/undo:", "gray"),
}
OUTCOME = {"pass": ("Pass", ":material/check_circle:", "green"), "fail": ("Fail", ":material/cancel:", "red"),
           "review": ("Review", ":material/visibility:", "orange"),
           "not_applicable": ("Not applicable", ":material/remove:", "gray")}
STEPS = ("Upload", "Extraction", "Normalization", "Vendor ID", "Classification", "Validation", "Exceptions",
         "Approval", "Journal entry", "Posting", "Payment")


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


def notice(as_of: str) -> None:
    st.caption(f":material/info: {SYNTHETIC_NOTICE} Figures are as of {fmt.day(as_of)}.")


def status_badge(status: str | None) -> None:
    label, icon, color = STATUS.get(status or "", ((status or "unknown").replace("_", " ").capitalize(),
                                                   ":material/help:", "gray"))
    st.badge(label, icon=icon, color=color)


def status_text(status: str | None) -> str:
    label, _, _ = STATUS.get(status or "", ((status or "—").replace("_", " ").capitalize(), "", ""))
    return label


def outcome_badge(outcome: str) -> None:
    label, icon, color = OUTCOME.get(outcome, (outcome, ":material/help:", "gray"))
    st.badge(label, icon=icon, color=color)


def role_label(role: str | None) -> str:
    return ROLE_LABELS.get(role or "", (role or "—").replace("_", " ").title())


def kpis(cards: list[tuple[str, str, str, str]], cols: int = 4) -> None:
    """Cards of (label, value, note, tone) where tone is good | warn | bad | info | ''."""
    body = "".join(
        f'<div class="ap-kpi {html.escape(tone)}"><div class="ap-kpi-label">{html.escape(label)}</div>'
        f'<div class="ap-kpi-value">{html.escape(value)}</div><div class="ap-kpi-note">{html.escape(note)}</div></div>'
        for label, value, note, tone in cards)
    st.html(f'<div class="ap-kpis" style="--cols:{int(cols)}">{body}</div>')


def stepper(status: str | None, *, held: bool = False) -> None:
    """Where a document is in the workflow (Upload → Payment)."""
    reached = {"received": 1, "extracted": 2, "extraction_failed": 1, "exception": 6, "pending_approval": 7,
               "approved": 8, "posted": 10, "paid": 11, "applied": 11, "rejected": 6, "duplicate": 6,
               "reversed": 10}.get(status or "", 0)
    stop = status in ("exception", "extraction_failed", "rejected", "duplicate") or held
    parts = []
    for i, name in enumerate(STEPS, start=1):
        cls = "done" if i <= reached else ""
        if i == reached + 1 and not stop:
            cls = "now"
        if i == reached + 1 and stop:
            cls = "stop"
        parts.append(f'<span class="ap-step {cls}">{html.escape(name)}</span>')
    st.html('<div class="ap-steps">' + "".join(parts) + "</div>")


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
