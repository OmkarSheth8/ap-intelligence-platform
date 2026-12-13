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

APP_NAME = "AP Intelligence"
PRODUCT = "AI Accounts Payable"
TAGLINE = "Intelligent invoice processing and automated accounting."
DISCLAIMER = ("This is a portfolio demonstration project. Not intended for enterprise use or processing "
              "confidential financial documents.")

CLOUD = (
    "PHN2ZyB4bWxucz0naHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmcnIHZpZXdCb3g9JzAgMCAyNCAyNCcgZmlsbD0nbm9uZScgc3Ry"
    "b2tlPScjMjU2M0VCJyBzdHJva2Utd2lkdGg9JzEuNicgc3Ryb2tlLWxpbmVjYXA9J3JvdW5kJyBzdHJva2UtbGluZWpvaW49J3Jv"
    "dW5kJz48cGF0aCBkPSdNNyAxOGE0LjUgNC41IDAgMCAxLS42LTguOTZBNiA2IDAgMCAxIDE4IDguNWE0IDQgMCAwIDEgLjUgNy45"
    "NycvPjxwYXRoIGQ9J00xMiAxMnY4Jy8+PHBhdGggZD0nTTguNSAxNS41IDEyIDEybDMuNSAzLjUnLz48L3N2Zz4="
)  # a cloud-upload icon (SVG); encoded, because the page sanitizer drops a style block holding markup

CSS = """
<style>
.block-container {max-width: 1320px; padding-top: 2.2rem; padding-bottom: 6rem; padding-left: 2rem; padding-right: 2rem;}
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
  .block-container {padding-left: 1rem; padding-right: 1rem; padding-top: 4.2rem;}}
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
/* Landing: the heading, the upload box and the disclaimer, centred */
.ap-kpi.text .ap-kpi-value {font-size: 1.3rem; line-height: 2.2rem;}
.ap-panel {background: #FFFFFF; border: 1px solid #E2E8F0; border-radius: 10px; padding: 14px 16px; height: 100%;}
.ap-panel-title {font-size: 0.95rem; font-weight: 700; color: #0F172A; margin-bottom: 0.6rem;}
.ap-panel-note {font-size: 0.76rem; color: #64748B; margin-top: 0.6rem;}
.ap-panel-empty {font-size: 0.86rem; color: #475569; background: #F8FAFC; border: 1px dashed #CBD5E1;
  border-radius: 8px; padding: 18px 14px; text-align: center;}
.ap-mini, .ap-grid {width: 100%; border-collapse: collapse; font-size: 0.84rem; color: #1E293B;}
.ap-mini td {padding: 5px 0; border-bottom: 1px solid #F1F5F9;}
.ap-mini .num, .ap-grid .num {text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap;}
.ap-mini tr.ap-total td {font-weight: 700; border-top: 1px solid #CBD5E1; border-bottom: none; padding-top: 7px;}
.ap-grid th {font-size: 0.72rem; font-weight: 600; letter-spacing: 0.04em; text-transform: uppercase; color: #64748B;
  text-align: left; padding: 6px 8px; border-bottom: 1px solid #E2E8F0; background: #F8FAFC; white-space: nowrap;}
.ap-grid td {padding: 6px 8px; border-bottom: 1px solid #F1F5F9; white-space: nowrap;}
.ap-grid tr.ap-first td {border-top: 1px solid #E2E8F0;}
.ap-scroll {overflow-x: auto;}
.ap-recon {margin-top: 0.7rem; font-size: 0.86rem; font-weight: 600; border-radius: 6px; padding: 6px 10px;}
.ap-recon.good {background: #F0FDF4; color: #15803D;} .ap-recon.bad {background: #FEF2F2; color: #B91C1C;}
.ap-recon.neutral {background: #F1F5F9; color: #475569;}
.ap-bar-row {margin-bottom: 0.45rem;}
.ap-bar-head {display: flex; justify-content: space-between; font-size: 0.82rem; color: #1E293B;}
.ap-bar-track {height: 6px; background: #EEF2F7; border-radius: 3px; margin-top: 3px;}
.ap-bar-fill {height: 6px; background: #2563EB; border-radius: 3px;}
.ap-hero {text-align: center; margin: 2.2rem 0 1.4rem 0;}
.ap-hero h1 {font-size: 2.3rem; font-weight: 700; color: #0F172A; margin: 0; padding: 0;}
.ap-hero p {font-size: 1.05rem; color: #475569; margin: 0.4rem 0 0 0;}
.ap-under {text-align: center; color: #334155; font-size: 0.97rem; margin: 0.9rem 0 0.3rem 0;}
.ap-disclaimer {text-align: center; color: #64748B; font-size: 0.8rem; margin: 0.2rem 0 1.2rem 0;}
.st-key-upload_box [data-testid="stFileUploaderDropzone"] {min-height: 280px; display: flex; flex-direction: column;
  align-items: center; justify-content: center; gap: 12px; padding: 30px 20px; border: 2px dashed #93C5FD;
  border-radius: 14px; background: #F8FAFF; text-align: center;}
.st-key-upload_box [data-testid="stFileUploaderDropzone"]::before {content: ""; order: 0; width: 60px; height: 60px;
  background: url("data:image/svg+xml;base64,{CLOUD}") center / contain no-repeat;}
.st-key-upload_box [data-testid="stFileUploaderDropzoneInstructions"] {order: 1;}
.st-key-upload_box [data-testid="stFileUploaderDropzoneInstructions"] span {font-size: 0;}
.st-key-upload_box [data-testid="stFileUploaderDropzoneInstructions"] span::before {content: "Upload your invoices";
  display: block; font-size: 1.3rem; font-weight: 600; color: #0F172A;}
.st-key-upload_box [data-testid="stFileUploaderDropzoneInstructions"] span::after {
  content: "Drag and drop your files here"; display: block; font-size: 0.97rem; color: #475569; margin-top: 4px;}
.st-key-upload_box [data-testid="stFileUploaderDropzone"] > span {order: 2;}
.st-key-upload_box [data-testid="stFileUploaderDropzone"] > span > button {background: #2563EB; color: #FFFFFF;
  border: none; padding: 0.6rem 1.6rem; font-weight: 600;}
.st-key-upload_box [data-testid="stFileUploaderDropzone"] > span > button > div {display: none;}
.st-key-upload_box [data-testid="stFileUploaderDropzone"] > span > button::after {content: "Browse Files"; font-size: 0.97rem;}
.st-key-upload_box [data-testid="stFileUploaderDropzone"] > span > button:hover {background: #1D4ED8; color: #FFFFFF;}
.st-key-upload_box [data-testid="stFileUploaderDropzone"]::after {content: "Supported formats: PDF, Word and Excel";
  order: 3; font-size: 0.85rem; color: #64748B;}
/* Rows of a results table with a button in the last column */
.ap-th {font-size: 0.78rem; font-weight: 600; color: #64748B; text-transform: uppercase; letter-spacing: 0.03em;}
.ap-cell {font-size: 0.93rem; color: #0F172A; overflow-wrap: anywhere; padding-top: 0.35rem;}
.ap-cell.num {font-variant-numeric: tabular-nums;}
.ap-rule {border-top: 1px solid #EEF2F6; margin: 0.15rem 0;}
@media (max-width: 640px) {.ap-th {display: none;} .ap-hero h1 {font-size: 1.8rem;}}
/* The floating assistant */
.st-key-chat_fab {position: fixed; right: 24px; bottom: 24px; z-index: 1001; width: auto !important;}
.st-key-chat_fab button {width: 58px; height: 58px; min-height: 58px; border-radius: 50%; padding: 0;
  background: #2563EB; color: #FFFFFF; border: none; box-shadow: 0 8px 22px rgba(37, 99, 235, 0.35);}
.st-key-chat_fab button:hover {background: #1D4ED8; color: #FFFFFF;}
.st-key-chat_fab button span[data-testid="stIconMaterial"] {font-size: 1.7rem;}
.st-key-chat_panel {position: fixed; right: 24px; bottom: 94px; width: min(380px, calc(100vw - 32px));
  z-index: 1000; background: #FFFFFF; border: 1px solid #E2E8F0; border-radius: 14px; padding: 12px 14px 10px 14px;
  box-shadow: 0 14px 36px rgba(15, 23, 42, 0.18); gap: 0.5rem;}
.st-key-chat_panel [data-testid="stHorizontalBlock"] {flex-wrap: nowrap; gap: 0.5rem;}
.st-key-chat_panel [data-testid="stColumn"] {min-width: 0 !important;}
.ap-log {max-height: min(340px, calc(100vh - 300px)); overflow-y: auto; display: flex; flex-direction: column-reverse;
  padding-right: 4px;}
.ap-chat-head {font-weight: 600; font-size: 1rem; color: #0F172A; padding-top: 0.3rem;}
.ap-msg {font-size: 0.9rem; line-height: 1.4; padding: 8px 11px; border-radius: 12px; margin: 0 0 8px 0;
  max-width: 88%; overflow-wrap: anywhere;}
.ap-msg.bot {background: #F1F5F9; color: #0F172A; margin-right: auto;}
.ap-msg.me {background: #2563EB; color: #FFFFFF; margin-left: auto;}
@media (max-width: 560px) {.st-key-chat_panel {right: 16px; bottom: 86px;} .st-key-chat_fab {right: 16px; bottom: 16px;}}
</style>
"""

# status → (label, icon, badge colour)
STATUS = {
    "received": ("Received", ":material/inbox:", "gray"),
    "extracted": ("Extracted", ":material/document_scanner:", "blue"),
    "extraction_failed": ("Not readable", ":material/block:", "red"),
    "exception": ("Needs attention", ":material/error:", "red"),
    "pending_approval": ("Ready to approve", ":material/pending_actions:", "blue"),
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


def stylesheet() -> str:
    return CSS.replace("{CLOUD}", CLOUD)


def setup_page() -> None:
    st.html(stylesheet())


def brand_svg() -> str:
    """The application name for the top of the sidebar (a small SVG word mark, white on the navy sidebar)."""
    import base64

    svg = ('<svg xmlns="http://www.w3.org/2000/svg" width="240" height="40" viewBox="0 0 240 40">'
           '<rect x="0" y="6" width="28" height="28" rx="7" fill="#2563EB"/>'
           '<path d="M8 25 L14 13 L20 25 M10.5 21 H17.5" stroke="#FFFFFF" stroke-width="2.4" fill="none" '
           'stroke-linecap="round" stroke-linejoin="round"/>'
           '<text x="38" y="27" font-family="Segoe UI, Helvetica, Arial, sans-serif" font-size="19" '
           f'font-weight="700" fill="#FFFFFF">{html.escape(APP_NAME)}</text></svg>')
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode("utf-8")).decode("ascii")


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
                     "try again.", icon=":material/error:")
    page.__name__ = getattr(render, "__name__", "page")
    return page


def action_error(exc: Exception) -> None:
    """A refusal from the workflow (safe to show: it names the rule, never internals)."""
    st.error(md(str(exc)), icon=":material/block:")

